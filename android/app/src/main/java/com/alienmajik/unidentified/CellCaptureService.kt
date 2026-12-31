package com.alienmajik.unidentified

import android.Manifest
import android.app.*
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.net.wifi.WifiManager
import android.os.*
import android.provider.Settings
import android.telephony.*
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.core.location.LocationManagerCompat
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

/**
 * Foreground service that asks the modem for its cells every N seconds, attaches location / battery / Wi-Fi context, and
 * hands each reading to the web analyzer through CellCapturePlugin. Between two samples it listens for service-state
 * changes (Android 12+), so a cell that holds the phone only for a moment is not missed, and on Android 15+ the network's
 * registration rejects are read from there as well. Readings taken while the WebView is not attached are buffered to a
 * JSON-lines file and drained on the next attach.
 */
class CellCaptureService : Service() {
    companion object {
        const val CHANNEL = "unidentified.capture"
        const val ALERT_CHANNEL = "unidentified.alerts"
        const val EXTRA_INTERVAL = "intervalMs"
        const val EXTRA_ALERTS = "alerts"
        const val EXTRA_BUFFER = "buffer"
        const val EXTRA_HIDDEN = "hidden"
        const val ACTION_STOP = "com.alienmajik.unidentified.STOP"
        /** Reasons given to [stateSink]. */
        const val REFUSED = "REFUSED"
        const val LOCATION_OFF = "LOCATION_OFF"
        const val NO_CELL = "NO_CELL"
        @Volatile var running = false; private set
        /**
         * The page has asked for the end; only a new start takes it back. The service ends a moment later than the page is told, and
         * the modem may still answer an earlier question: such a reading would be stored again after "Delete my history".
         */
        @Volatile var stopping = false
        /** Why a running capture records nothing at the moment, or "". */
        @Volatile var paused = ""; private set
        @Volatile var sink: ((JSONObject) -> Unit)? = null
        /** Told when the capture starts, pauses or stops, also when that happens outside the app (notification, system), and when [said] is new. */
        @Volatile var stateSink: ((Boolean, String) -> Unit)? = null
        /** The last alert the service raised itself, for the page: its notification may only say that there is one. Not stored, because it names a cell. */
        @Volatile var said: JSONObject? = null
        /** What an alert says to everybody who sees the phone, until the page has sent it in the user's language. */
        private const val HIDDEN = "Urgent: open the app to see what changed."
        private const val MAX_BUFFER = 16L * 1024 * 1024
        /** A time stamp older than this is taken for a modem that does not fill it in properly, not for an old measurement. */
        private const val MAX_AGE = 5 * 60_000L
        /** A position further away in time than this says nothing about where a cell was measured. */
        private const val MAX_FIX_AGE = 120_000L
        private const val BOOTS = "boots"     // number of starts of the phone at the last capture
        private const val NOTE = 1            // the service's own notification; the plugin uses 4 for its intent, the page ids from 1000
        private const val NOTE_STOPPED = 2
        private const val NOTE_2G = 100       // + SIM slot
        private const val NOTE_STRONG = 110   // + SIM slot
        fun bufferFile(ctx: Context) = File(ctx.filesDir, "capture-buffer.jsonl")
        /** Held while a reading is appended to the buffer and while the page takes the buffer over: nothing falls in between. */
        val bufferLock = Any()
        fun prefs(ctx: Context): SharedPreferences = ctx.getSharedPreferences("capture", Context.MODE_PRIVATE)

        fun createChannels(ctx: Context) {
            if (Build.VERSION.SDK_INT < 26) return
            val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Capture service", NotificationManager.IMPORTANCE_LOW))
            // no lockscreenVisibility: Android discards what an app sets there, only the user can. Each notification has to see to it itself
            nm.createNotificationChannel(NotificationChannel(ALERT_CHANNEL, "Rogue cell alerts", NotificationManager.IMPORTANCE_HIGH).apply { enableVibration(true) })
        }
    }

    private val handler = Handler(Looper.getMainLooper())
    private var intervalMs = 5000L
    private var alerts = true
    private var buffer = true
    /** Shown in place of an alert's title and text, which anybody may read on a locked phone; empty when the user wants them there. */
    private var hidden = HIDDEN
    private lateinit var tm: TelephonyManager
    private lateinit var lm: LocationManager
    private lateinit var nm: NotificationManager
    private var lastLoc: Location? = null
    /** What is remembered per SIM. [at] is the time stamp of the newest reading, [last] its text without the context fields. */
    private class SimState { var key = ""; var at = 0L; var last = ""; var tech = ""; var highTech = ""; var highTechAt = 0L; var dropAt = 0L; var reject = "" }
    private val sims = HashMap<String, SimState>()
    private var lastCellAt = 0L
    private var wakeLock: PowerManager.WakeLock? = null
    private val seenCells = HashSet<String>()
    /** Cell → time stamp of its last reading. */
    private val sent = HashMap<String, Long>()
    /** When the phone was started, if that happened since the last capture; goes out with the next reading. */
    private var rebootedAt = 0L

    private val locListener = object : LocationListener {
        override fun onLocationChanged(l: Location) { if (CellReadings.better(lastLoc, l)) lastLoc = l }
        @Deprecated("x") override fun onStatusChanged(p: String?, s: Int, e: Bundle?) {}
        override fun onProviderEnabled(p: String) {}
        override fun onProviderDisabled(p: String) {}
    }

    private val tick = object : Runnable {
        override fun run() {
            quietly { sample() }
            quietly { checkPaused() }
            if (running) handler.postDelayed(this, intervalMs)
        }
    }

    /** Telephony calls fail in vendor-specific ways; one bad answer must not end a capture that runs for days. */
    private inline fun quietly(f: () -> Unit) { try { f() } catch (e: Exception) { /* keep going */ } }

    override fun onCreate() {
        super.onCreate()
        tm = getSystemService(Context.TELEPHONY_SERVICE) as TelephonyManager
        lm = getSystemService(Context.LOCATION_SERVICE) as LocationManager
        nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        createChannels(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // with the id: a start that is already on its way must win, or Android ends the app for a foreground service that never came
        if (intent?.action == ACTION_STOP) { stopping = true; stopSelf(startId); return START_NOT_STICKY }
        stopping = false
        // the system restarts the service without an intent after it killed the process: go on with the same settings
        val p = prefs(this)
        intervalMs = (intent?.getLongExtra(EXTRA_INTERVAL, 5000L) ?: p.getLong(EXTRA_INTERVAL, 5000L)).coerceIn(2000L, 600_000L)
        alerts = intent?.getBooleanExtra(EXTRA_ALERTS, true) ?: p.getBoolean(EXTRA_ALERTS, true)
        buffer = intent?.getBooleanExtra(EXTRA_BUFFER, true) ?: p.getBoolean(EXTRA_BUFFER, true)
        hidden = intent?.getStringExtra(EXTRA_HIDDEN) ?: p.getString(EXTRA_HIDDEN, null) ?: HIDDEN
        p.edit().putLong(EXTRA_INTERVAL, intervalMs).putBoolean(EXTRA_ALERTS, alerts).putBoolean(EXTRA_BUFFER, buffer).putString(EXTRA_HIDDEN, hidden).apply()
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(NOTE, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION) else startForeground(NOTE, notification())
        } catch (e: Exception) {
            // Android 12+: not allowed from the background. Android 14+: location permission missing or only valid while the app is open
            val s = stateSink
            if (s != null) s(false, REFUSED)
            else if (intent == null) quietly { note(NOTE_STOPPED, CHANNEL, "Unidentified has stopped", "Android ended it and did not allow a restart in the background. Tap to open the app and start it again.", NotificationCompat.VISIBILITY_PUBLIC) }
            stopSelf(startId); return START_NOT_STICKY
        }
        nm.cancel(NOTE_STOPPED)
        startLocation()
        if (!running) {
            lastCellAt = SystemClock.elapsedRealtime()
            // counted by Android: comparing clock times would take every correction of the clock for a reboot
            val boots = Settings.Global.getInt(contentResolver, Settings.Global.BOOT_COUNT, 0); val before = p.getInt(BOOTS, 0)
            if (before in 1 until boots) rebootedAt = System.currentTimeMillis() - SystemClock.elapsedRealtime()
            if (boots != before) p.edit().putInt(BOOTS, boots).apply()
        }
        running = true
        // the sampling timer stands still while the CPU sleeps; without this, capture has gaps with the screen off
        if (wakeLock == null) quietly {
            wakeLock = (getSystemService(Context.POWER_SERVICE) as PowerManager)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "unidentified:capture").apply { setReferenceCounted(false); acquire() }
        }
        stateSink?.invoke(true, paused)
        handler.removeCallbacks(tick); handler.post(tick)
        return START_STICKY
    }

    override fun onDestroy() {
        running = false; paused = ""
        handler.removeCallbacks(tick)
        watch(emptyList())
        quietly { lm.removeUpdates(locListener) }
        quietly { wakeLock?.release() }
        wakeLock = null
        stateSink?.invoke(false, "")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    /** The name matters: Android lint takes a method called check…Permission for a check, and android-check in codemagic.yaml fails without one. */
    private fun checkOwnPermission(p: String) = ContextCompat.checkSelfPermission(this, p) == PackageManager.PERMISSION_GRANTED

    private fun open(code: Int) = PendingIntent.getActivity(this, code, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)

    /**
     * Not for the lock screen: it would say for days what the owner of the phone is doing. The words are neutral as well, because
     * the first release of Android 13 shows it there all the same.
     */
    private fun notification(): Notification {
        val stop = PendingIntent.getService(this, 1, Intent(this, CellCaptureService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setContentTitle(if (paused.isEmpty()) "Unidentified is running" else "Unidentified is paused")
            .setContentText(when (paused) {
                LOCATION_OFF -> "Location is switched off. The capture goes on when it is on again."
                NO_CELL -> "No service or airplane mode. The capture goes on by itself."
                else -> "Sampling every ${intervalMs / 1000}s · tap to open"
            })
            .setVisibility(NotificationCompat.VISIBILITY_SECRET).setOngoing(true).setOnlyAlertOnce(true).setContentIntent(open(2))
            .addAction(0, "Stop", stop).build()
    }

    /** [visibility]: PRIVATE leaves it to the phone's settings whether a locked phone shows the text, and most show it. */
    private fun note(id: Int, channel: String, title: String, body: String, visibility: Int) {
        if (Build.VERSION.SDK_INT >= 33 && !checkOwnPermission(Manifest.permission.POST_NOTIFICATIONS)) return
        nm.notify(id, NotificationCompat.Builder(this, channel).setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle(title).setContentText(body).setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH).setVisibility(visibility).setAutoCancel(true).setContentIntent(open(3)).build())
    }

    /** An alert of the service's own. */
    private fun alarm(id: Int, title: String, body: String) {
        said = JSONObject().put("title", title).put("body", body).put("t", System.currentTimeMillis())
        if (hidden.isEmpty()) note(id, ALERT_CHANNEL, title, body, NotificationCompat.VISIBILITY_PRIVATE)
        else note(id, ALERT_CHANNEL, "Unidentified", hidden, NotificationCompat.VISIBILITY_PUBLIC)
        stateSink?.invoke(true, paused)
    }

    /** Say so when nothing is recorded: a capture that looks alive but sees no cells gives false comfort. */
    private fun checkPaused() {
        if (!running) return
        val why = when {
            !LocationManagerCompat.isLocationEnabled(lm) -> { lastCellAt = SystemClock.elapsedRealtime(); LOCATION_OFF }      // when it is on again, the wait for a cell starts anew
            SystemClock.elapsedRealtime() - lastCellAt > maxOf(60_000L, 4 * intervalMs) -> NO_CELL
            else -> ""
        }
        if (why == paused) return
        paused = why
        nm.notify(NOTE, notification())
        stateSink?.invoke(true, why)
    }

    private fun startLocation() {
        if (!checkOwnPermission(Manifest.permission.ACCESS_FINE_LOCATION)) return
        for (prov in listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)) try {
            if (prov !in lm.allProviders) continue
            lm.getLastKnownLocation(prov)?.let { if (CellReadings.better(lastLoc, it)) lastLoc = it }
            // no minimum distance: a phone that lies still must keep confirming its position, or an old one could not be told from
            // a lost one. A provider that is switched off starts to deliver when it is switched on.
            lm.requestLocationUpdates(prov, 3000L, 0f, locListener, Looper.getMainLooper())
        } catch (e: Exception) { /* SecurityException, or a provider this phone does not have */ }
    }

    // ---------- sampling ----------

    /** SIM slot → subscription id for every SIM in use. Needs no permission, unlike the list of subscriptions. */
    private fun subscriptions(): List<Pair<Int, Int>> {
        if (Build.VERSION.SDK_INT < 29) return emptyList()
        val sm = getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE) as? SubscriptionManager ?: return emptyList()
        val slots = if (Build.VERSION.SDK_INT >= 30) tm.activeModemCount else @Suppress("DEPRECATION") tm.phoneCount
        return (0 until slots).mapNotNull { slot ->
            val id = if (Build.VERSION.SDK_INT >= 34) SubscriptionManager.getSubscriptionId(slot) else @Suppress("DEPRECATION") sm.getSubscriptionIds(slot)?.firstOrNull()
            if (id != null && SubscriptionManager.isValidSubscriptionId(id)) slot to id else null
        }
    }

    /**
     * Android 10+: getAllCellInfo() only returns what the system has cached, so the modem is asked first, and once per SIM:
     * a request refreshes one SIM only, and its answer says whose cells these are. The system rate-limits this to one question
     * every 2 s (10 s with the screen off) and repeats its last answer in between; publish() drops those repeats.
     */
    private fun sample() {
        if (!checkOwnPermission(Manifest.permission.ACCESS_FINE_LOCATION)) return
        val subs = subscriptions()
        watch(subs)
        if (Build.VERSION.SDK_INT < 29 || subs.isEmpty()) { cached(subs); return }
        // the system's list is the way out when a SIM fails, and comes last: it also holds what the other SIMs have answered
        var open = subs.size; var failed = false
        fun done(ok: Boolean) { if (!ok) failed = true; if (--open == 0 && failed) quietly { cached(subs) } }
        for ((slot, sub) in subs) try {
            val own = tm.createForSubscriptionId(sub)
            own.requestCellInfoUpdate(mainExecutor, object : TelephonyManager.CellInfoCallback() {
                override fun onCellInfo(cellInfo: MutableList<CellInfo>) { quietly { oneSim("sim$slot", slot, own, cellInfo) }; done(true) }
                override fun onError(errorCode: Int, detail: Throwable?) = done(false)
            })
        } catch (e: Exception) { done(false) }
    }

    /** The system's list covers all SIMs without saying which cell belongs to which. */
    private fun cached(subs: List<Pair<Int, Int>>) {
        if (!checkOwnPermission(Manifest.permission.ACCESS_FINE_LOCATION)) return
        val infos: List<CellInfo> = tm.allCellInfo ?: return
        val serving = infos.filter { CellReadings.serving(it) && CellReadings.of(it)?.let(CellReadings::complete) == true }
        val new = serving.filter { val at = CellReadings.stamp(it); at <= 0 || sent[CellReadings.key(CellReadings.of(it)!!)] != at }
        if (new.isEmpty() && serving.isNotEmpty()) return
        if (subs.size == 1 || serving.size <= 1) {
            val slot = subs.firstOrNull()?.first ?: 0
            oneSim(if (subs.size == 1) "sim$slot" else simOf(serving.firstOrNull()), slot, tm, infos); return
        }
        // Two serving cells: leave the neighbours out rather than guess whose they are. The operator tells the SIMs apart;
        // the position in the list does not, it changes when one SIM loses service.
        for ((i, ci) in serving.withIndex()) if (ci in new) CellReadings.of(ci)?.let { publish(simOf(ci), i, it, CellReadings.stamp(ci), null) }
    }
    private fun simOf(ci: CellInfo?) = ci?.let { c -> CellReadings.of(c)?.let { "${it.optString("mcc")}-${it.optString("mnc")}" } } ?: "sim0"

    /** One reading for the serving cell of one SIM, with the other cells it measures as neighbours. */
    private fun oneSim(sim: String, slot: Int, own: TelephonyManager, infos: List<CellInfo>) {
        val neighbors = JSONArray(); var best: CellInfo? = null; var reading: JSONObject? = null; var anchor = false
        for (ci in infos) {
            val o = CellReadings.of(ci) ?: continue
            if (!ci.isRegistered) { neighbors.put(JSONObject().put("cid", o.optString("cid")).put("pci", o.opt("pci")).put("rssi", o.opt("rssi")).put("tech", o.optString("tech"))); continue }
            if (!CellReadings.serving(ci) || !o.has("cid") || !o.has("lac")) continue
            // several registered cells: the one the modem calls primary, else the first
            val primary = Build.VERSION.SDK_INT >= 28 && ci.cellConnectionStatus == CellInfo.CONNECTION_PRIMARY_SERVING
            if (best == null || primary && !anchor) { best = ci; reading = o; anchor = primary }
        }
        val s = reading ?: return
        // some modems leave the operator out of the cell they are registered on; it is the network the SIM is registered with
        if (!s.has("mcc")) own.networkOperator?.takeIf { it.length in 5..6 && it.all(Char::isDigit) }?.let { s.put("mcc", it.take(3)).put("mnc", it.drop(3)) }
        if (CellReadings.complete(s)) publish(sim, slot, s, CellReadings.stamp(best!!), neighbors)
    }

    /** Adds time, position and context to a reading and hands it on, unless it is the modem's previous answer once more. */
    private fun publish(simKey: String, slot: Int, s: JSONObject, stamp: Long, neighbors: JSONArray?) {
        if (!running || stopping) return
        val el = SystemClock.elapsedRealtime(); val age = el - stamp; val dated = stamp > 0 && age in 0..MAX_AGE
        val sim = sims.getOrPut(simKey) { SimState() }
        if (neighbors != null) s.put("neighbors", neighbors)
        val text = "$stamp $s"
        if (text == sim.last || dated && stamp < sim.at) { if (!dated) lastCellAt = el; return }
        lastCellAt = el
        sim.last = text; if (dated) sim.at = stamp
        sim.key = CellReadings.key(s); if (dated) sent[sim.key] = stamp
        val at = if (dated) stamp else el
        val now = System.currentTimeMillis()
        s.put("t", now - (el - at)).put("slot", slot)
        lastLoc?.let {
            if (Math.abs(it.elapsedRealtimeNanos / 1_000_000 - at) <= MAX_FIX_AGE) { s.put("lat", it.latitude).put("lon", it.longitude).put("acc", it.accuracy); if (it.hasSpeed()) s.put("speed", it.speed) }
        }
        batteryPct()?.let { s.put("battery", it) }
        wifi()?.let { s.put("wifiBssid", it.first).put("wifiSsid", it.second) }
        if (rebootedAt > 0) { s.put("rebooted", rebootedAt); rebootedAt = 0 }
        s.put("src", "live")
        if (alerts) nativeHeuristics(s, slot, sim)
        sim.tech = s.optString("tech"); if (sim.tech == "4G" || sim.tech == "5G") { sim.highTech = sim.tech; sim.highTechAt = el }
        synchronized(bufferLock) {
            if (stopping) return
            val cb = sink
            if (cb != null) cb(s) else if (buffer) quietly { val f = bufferFile(this); if (f.length() < MAX_BUFFER) f.appendText(s.toString() + "\n") }
        }
    }

    // ---------- between two samples ----------

    private var watched: List<Pair<Int, Int>> = emptyList()
    private val watchers = ArrayList<Pair<TelephonyManager, Any>>()   // Any: the class does not exist below Android 12

    /** Listen for service-state changes on these SIMs (and no others any more). */
    private fun watch(subs: List<Pair<Int, Int>>) {
        if (Build.VERSION.SDK_INT < 31 || subs == watched) return
        for ((m, w) in watchers) quietly { m.unregisterTelephonyCallback(w as TelephonyCallback) }
        watchers.clear(); watched = subs
        for ((slot, sub) in subs) quietly {
            val m = tm.createForSubscriptionId(sub); val w = ServiceWatch(slot)
            m.registerTelephonyCallback(mainExecutor, w); watchers.add(m to w)
        }
    }

    @androidx.annotation.RequiresApi(31)
    private inner class ServiceWatch(val slot: Int) : TelephonyCallback(), TelephonyCallback.ServiceStateListener {
        override fun onServiceStateChanged(serviceState: ServiceState) = quietly { service(slot, serviceState) }
    }

    /**
     * The phone moved to another cell or lost its registration. The message names the cell but carries no signal level, so
     * the regular sample is brought forward as well. A reject is published once, with the cell that sent it.
     */
    @androidx.annotation.RequiresApi(31)
    private fun service(slot: Int, state: ServiceState) {
        if (!running || !checkOwnPermission(Manifest.permission.ACCESS_FINE_LOCATION)) return
        val simKey = "sim$slot"; val sim = sims.getOrPut(simKey) { SimState() }; val el = SystemClock.elapsedRealtime()
        // packet domain first: the circuit-switched entry of an LTE phone may name another cell
        val regs = state.networkRegistrationInfoList.filter { it.transportType == AccessNetworkConstants.TRANSPORT_TYPE_WWAN }.sortedByDescending { it.domain and NetworkRegistrationInfo.DOMAIN_PS }
        val on = regs.filter { if (Build.VERSION.SDK_INT >= 34) it.isNetworkRegistered else @Suppress("DEPRECATION") it.isRegistered }
        val cell = on.firstNotNullOfOrNull { r -> CellReadings.of(r.cellIdentity)?.takeIf(CellReadings::complete) }
        if (cell != null) {
            sim.reject = ""
            if (CellReadings.key(cell) != sim.key) { publish(simKey, slot, cell, el, null); soon() }
        } else if (Build.VERSION.SDK_INT >= 35) for (r in regs) {
            val cause = r.rejectCause; if (cause !in 1..255 || r.isNetworkSearching) continue
            val o = CellReadings.of(r.cellIdentity)?.takeIf(CellReadings::complete) ?: continue
            val id = "$cause ${CellReadings.key(o)}"; if (id == sim.reject) continue      // both domains report it, and it stays until the next success
            sim.reject = id
            publish(simKey, slot, o.put("reject", cause), el, null); soon()
        }
    }

    private fun soon() { handler.removeCallbacks(tick); handler.postDelayed(tick, 500) }

    // ---------- alerts without the page ----------

    /** Lightweight alerts that work even when the WebView is not running. The full scoring happens in JS. */
    private fun nativeHeuristics(s: JSONObject, slot: Int, sim: SimState) {
        val tech = s.optString("tech"); val el = SystemClock.elapsedRealtime(); val key = CellReadings.key(s); val cid = s.optString("cid")
        // a phone at the edge of LTE coverage flips between the two for hours: once in five minutes is enough
        if (tech == "2G" && sim.tech != "2G" && sim.highTech.isNotEmpty() && el - sim.highTechAt < 10 * 60_000 && (sim.dropAt == 0L || el - sim.dropAt > 5 * 60_000)) {
            sim.dropAt = el
            alarm(NOTE_2G + slot, "Dropped to 2G", "Phone fell back from ${sim.highTech} to GSM cell $cid. 2G cannot authenticate the network. Consider airplane mode.")
        }
        val rssi = s.optInt("rssi", -120)
        // with the page attached, its scoring decides about this one
        if (sink == null && !seenCells.contains(key) && rssi > -60 && (tech == "2G" || s.optJSONArray("neighbors")?.length() == 0))
            alarm(NOTE_STRONG + slot, "Unknown strong cell", "New $tech cell $cid at $rssi dBm${if (tech == "2G") "" else " with no neighbors"}. Open Unidentified to see the score.")
        if (s.has("rssi")) seenCells.add(key)      // a service state names a cell before it is measured
    }

    // ---------- context ----------

    private fun batteryPct(): Int? {
        val i = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return null
        val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1); val scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
        return if (level < 0 || scale <= 0) null else level * 100 / scale
    }

    private fun wifi(): Pair<String, String>? = try {
        @Suppress("DEPRECATION") val info = (applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager).connectionInfo
        val b = info?.bssid; if (b == null || b == "02:00:00:00:00:00") null else Pair(shortHash(b), shortHash(info.ssid ?: ""))
    } catch (e: Exception) { null }

    /** The analyzer only needs to know whether the network name or the access point changed, so neither leaves this process. */
    private fun shortHash(s: String): String =
        MessageDigest.getInstance("SHA-256").apply { update(salt) }.digest(s.toByteArray()).take(8).joinToString("") { "%02x".format(it) }

    /** Random per install: hashes stay comparable on this phone but cannot be reversed by trying all addresses. */
    private val salt: ByteArray by lazy {
        val p = prefs(this)
        val hex = p.getString("bssidSalt", null) ?: ByteArray(16).also { java.security.SecureRandom().nextBytes(it) }
            .joinToString("") { "%02x".format(it) }.also { p.edit().putString("bssidSalt", it).apply() }
        hex.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    }
}
