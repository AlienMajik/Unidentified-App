package com.alienmajik.unidentified

import android.Manifest
import android.app.ActivityManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.Uri
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings
import android.telephony.TelephonyManager
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.location.LocationManagerCompat
import androidx.lifecycle.Lifecycle
import com.getcapacitor.*
import com.getcapacitor.annotation.CapacitorPlugin
import com.getcapacitor.annotation.Permission
import com.getcapacitor.annotation.PermissionCallback
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicReference

@CapacitorPlugin(
    name = "CellCapture",
    permissions = [
        Permission(alias = "location", strings = [Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION]),
        Permission(alias = "notifications", strings = [Manifest.permission.POST_NOTIFICATIONS])
    ]
)
class CellCapturePlugin : Plugin() {

    // looked at again on the plugin's thread: what was still in its queue must not reach the page after the answer to stop() or forget()
    private val readingSink: (JSONObject) -> Unit = { reading -> val r = JSObject.fromJSONObject(reading); bridge.execute { if (!CellCaptureService.stopping) notifyListeners("reading", r) } }
    private val stateSink: (Boolean, String) -> Unit = { on, why ->
        starting.getAndSet(null)?.let { if (on) it.resolve(started()) else it.reject("Android did not allow the capture to start. Open the app and try again.", why) }
        emit("state", JSObject().put("running", on).put("why", why))
    }
    /** The start() call that waits for the service to say whether Android let it run. */
    private val starting = AtomicReference<PluginCall?>()
    @Volatile private var askedNotifications = false

    override fun load() {
        CellCaptureService.createChannels(context)          // notify() after an import needs the channel before any capture ran
        CellCaptureService.stateSink = stateSink
    }

    override fun handleOnDestroy() {
        // the Activity is gone while the service may go on: let it buffer to the file again
        if (CellCaptureService.sink === readingSink) CellCaptureService.sink = null
        if (CellCaptureService.stateSink === stateSink) CellCaptureService.stateSink = null
        super.handleOnDestroy()
    }

    /** Capacitor keeps listeners and retained events in plain maps that belong to its plugin thread. */
    private fun emit(name: String, data: JSObject, retain: Boolean = false) = bridge.execute { notifyListeners(name, data, retain) }

    /**
     * The service writes to its buffer until the page asks for readings: whatever came in before is delivered first, and
     * nothing is lost when the page never asks. Runs on the plugin thread, where emit() queues what arrives meanwhile.
     */
    @PluginMethod(returnType = PluginMethod.RETURN_NONE)
    override fun addListener(call: PluginCall) {
        super.addListener(call)
        if (call.getString("eventName") != "reading") return
        val f = CellCaptureService.bufferFile(context); val taken = File(f.path + ".taken")
        deliver(taken)                                     // the app was closed while it was reading this
        synchronized(CellCaptureService.bufferLock) { f.renameTo(taken); CellCaptureService.sink = readingSink }
        deliver(taken)
    }

    private fun deliver(f: File) {
        if (!f.exists()) return
        try {
            f.forEachLine { line ->
                if (line.isNotBlank()) try { notifyListeners("reading", JSObject.fromJSONObject(JSONObject(line))) } catch (e: Exception) { /* a line cut off when the process was killed */ }
            }
        } catch (e: Exception) {
        } finally { f.delete() }
    }

    // ---------- capture ----------

    /** {intervalMs, alerts, buffer, hidden}: also called while the capture runs, to change these. hidden: see CellCaptureService. */
    @PluginMethod
    fun start(call: PluginCall) {
        if (!hasModem()) { call.reject("This device has no mobile radio", "NO_RADIO"); return }
        if (getPermissionState("location") != PermissionState.GRANTED) { requestPermissionForAlias("location", call, "afterPerm"); return }
        afterPerm(call)
    }

    /**
     * A tablet that takes a SIM for data only may not declare the telephony feature, although its modem reports cells like any
     * other (some tablets with a SIM for data). The number of modems is 0 where there is neither voice, SMS nor mobile data.
     */
    private fun hasModem(): Boolean {
        if (context.packageManager.hasSystemFeature(PackageManager.FEATURE_TELEPHONY)) return true
        val tm = context.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager ?: return false
        return try { (if (Build.VERSION.SDK_INT >= 30) tm.activeModemCount else @Suppress("DEPRECATION") tm.phoneCount) > 0 } catch (e: Exception) { false }
    }

    @PermissionCallback
    private fun afterPerm(call: PluginCall) {
        if (getPermissionState("location") != PermissionState.GRANTED) {
            // refused for good, the system shows no question any more: only its settings page helps then
            call.reject("Precise location permission is required to read cell identities", if (getPermissionState("location") == PermissionState.DENIED) "LOCATION_BLOCKED" else "LOCATION_DENIED"); return
        }
        // ask for notifications once (a refusal must not block the capture)
        if (mayAskNotifications()) { askedNotifications = true; requestPermissionForAlias("notifications", call, "afterNotif") } else doStart(call)
    }

    @PermissionCallback
    private fun afterNotif(call: PluginCall) { doStart(call) }

    private fun mayAskNotifications() = Build.VERSION.SDK_INT >= 33 && !askedNotifications &&
        getPermissionState("notifications").let { it == PermissionState.PROMPT || it == PermissionState.PROMPT_WITH_RATIONALE }

    private fun doStart(call: PluginCall) {
        val lm = context.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        if (!CellCaptureService.running && !LocationManagerCompat.isLocationEnabled(lm)) {      // a running capture only gets new settings
            call.reject("Location is switched off. Android reports cell identities only while it is on.", CellCaptureService.LOCATION_OFF); return
        }
        val i = Intent(context, CellCaptureService::class.java)
            .putExtra(CellCaptureService.EXTRA_INTERVAL, call.getDouble("intervalMs", 5000.0)!!.toLong())
            .putExtra(CellCaptureService.EXTRA_ALERTS, call.getBoolean("alerts", true)!!)
            .putExtra(CellCaptureService.EXTRA_BUFFER, call.getBoolean("buffer", true)!!)
            .putExtra(CellCaptureService.EXTRA_HIDDEN, call.getString("hidden"))
        // the answer comes from the service: Android may still refuse when it asks to run in the foreground
        starting.getAndSet(call)?.resolve(started())
        // an exception that leaves a plugin method ends the app, so turn it into a rejection
        try {
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i) else context.startService(i)
        } catch (e: Exception) { if (starting.compareAndSet(call, null)) call.reject("Could not start the capture service: ${e.message}", CellCaptureService.REFUSED, e) }
    }

    /**
     * restricted: the user set this app's battery use to "Restricted"; Android then ends the capture soon after the app is left.
     * notifications: without them there are no alerts, and nothing shows that a capture goes on after the app was closed.
     */
    private fun started(): JSObject = JSObject().put("running", true).put("restricted",
        Build.VERSION.SDK_INT >= 28 && (context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager).isBackgroundRestricted)
        .put("notifications", notifies())

    /** The user can also switch off one kind alone, from the notification itself: then the alerts, or the sign of a running capture, are gone. */
    private fun notifies() = NotificationManagerCompat.from(context).run {
        areNotificationsEnabled() && listOf(CellCaptureService.CHANNEL, CellCaptureService.ALERT_CHANNEL).none { getNotificationChannelCompat(it)?.importance == NotificationManagerCompat.IMPORTANCE_NONE }
    }

    @PluginMethod
    fun stop(call: PluginCall) {
        endCapture()
        call.resolve(JSObject().put("running", false))
    }

    private fun endCapture() {
        synchronized(CellCaptureService.bufferLock) { CellCaptureService.stopping = true }
        val i = Intent(context, CellCaptureService::class.java)
        // through the service's own queue: stopService() between startForegroundService() and the service's first command ends the app
        val told = (CellCaptureService.running || starting.get() != null) && try { context.startService(Intent(i).setAction(CellCaptureService.ACTION_STOP)) != null } catch (e: Exception) { false }
        if (!told) context.stopService(i)
    }

    /** alert: what the service raised itself since the last call, {title, body, t}. */
    @PluginMethod
    fun status(call: PluginCall) {
        val said = CellCaptureService.said; CellCaptureService.said = null
        call.resolve(JSObject().put("running", CellCaptureService.running).put("why", CellCaptureService.paused).put("native", true)
            .put("notifications", notifies()).put("alert", said))
    }

    /**
     * Everything the native side has kept: buffered readings, a shared file, the salt of the Wi-Fi hashes, the boot counter,
     * notifications, and the web view's cache, whose map tiles show which places were looked at. {all}: the whole app as after its
     * installation. Android ends the app for that, so then there is an answer only when it refuses.
     */
    @PluginMethod
    fun forget(call: PluginCall) {
        endCapture()
        synchronized(CellCaptureService.bufferLock) { val f = CellCaptureService.bufferFile(context); f.delete(); File(f.path + ".taken").delete() }
        CellCaptureService.said = null                     // it names a cell
        MainActivity.inbox(context).deleteRecursively()
        CellCaptureService.prefs(context).edit().clear().apply()
        val all = call.getBoolean("all", false)!!
        bridge.executeOnMainThread {
            NotificationManagerCompat.from(context).cancelAll()
            bridge.webView.clearCache(true)
            val refused = all && try { !(context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager).clearApplicationUserData() } catch (e: Exception) { true }
            if (refused) call.reject("Android did not reset the app") else call.resolve()
        }
    }

    // ---------- alerts ----------

    @PluginMethod
    fun notify(call: PluginCall) {
        // an import can raise the first alert before any capture asked for the permission. Only with the app on screen: the question cannot be shown otherwise
        if (mayAskNotifications() && activity?.lifecycle?.currentState?.isAtLeast(Lifecycle.State.RESUMED) == true) {
            askedNotifications = true; requestPermissionForAlias("notifications", call, "afterNotify")
        } else post(call)
    }

    @PermissionCallback
    private fun afterNotify(call: PluginCall) { post(call) }

    /** public: the text is neutral and may be read on a locked phone. Otherwise the phone's settings decide. */
    private fun post(call: PluginCall) {
        val title = call.getString("title", "Unidentified")!!; val body = call.getString("body", "")!!
        val open = PendingIntent.getActivity(context, 4, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(context, CellCaptureService.ALERT_CHANNEL).setSmallIcon(android.R.drawable.stat_sys_warning)
            .setContentTitle(title).setContentText(body).setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH).setVisibility(if (call.getBoolean("public", false)!!) NotificationCompat.VISIBILITY_PUBLIC else NotificationCompat.VISIBILITY_PRIVATE).setAutoCancel(true).setContentIntent(open).build()
        val nm = NotificationManagerCompat.from(context); val shown = nm.areNotificationsEnabled()
        try { nm.notify(call.getInt("id", 7)!!, n) } catch (e: SecurityException) {}
        call.resolve(JSObject().put("shown", shown))
    }

    @PluginMethod
    fun vibrate(call: PluginCall) {
        val ms = call.getInt("ms", 500)!!.toLong().coerceIn(1L, 5000L)
        val v: Vibrator? = if (Build.VERSION.SDK_INT >= 31) (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager).defaultVibrator
                           else @Suppress("DEPRECATION") context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        if (v != null) { if (Build.VERSION.SDK_INT >= 26) v.vibrate(VibrationEffect.createWaveform(longArrayOf(0, ms, 120, ms), -1)) else @Suppress("DEPRECATION") v.vibrate(ms) }
        call.resolve()
    }

    // ---------- system settings ----------

    /** Opens the first of these pages that this phone has. Trying is the only reliable test: Android 11+ hides from an app which others could answer. */
    private fun openFirst(call: PluginCall, vararg pages: Intent) {
        for (i in pages) try {
            context.startActivity(i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); call.resolve(JSObject().put("opened", i.action)); return
        } catch (e: Exception) { /* ActivityNotFoundException, or a vendor page that is not exported */ }
        call.reject("no settings activity found")
    }

    @PluginMethod
    fun openAirplaneSettings(call: PluginCall) = openFirst(call, Intent(Settings.ACTION_AIRPLANE_MODE_SETTINGS), Intent(Settings.ACTION_WIRELESS_SETTINGS))

    /** Opens the SIM / mobile-network settings page where Android 12+ exposes the "Allow 2G" switch. */
    @PluginMethod
    fun open2GSettings(call: PluginCall) = openFirst(call,
        Intent(Settings.ACTION_NETWORK_OPERATOR_SETTINGS),            // Network & internet -> SIMs (has "Allow 2G")
        Intent("android.settings.MOBILE_DATA_SETTINGS"),
        Intent(Settings.ACTION_WIRELESS_SETTINGS))

    @PluginMethod
    fun openLocationSettings(call: PluginCall) = openFirst(call, Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))

    @PluginMethod
    fun openAppSettings(call: PluginCall) = openFirst(call, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))

    // ---------- shared files ----------

    /** Called by MainActivity when a file is shared/opened into the app. */
    fun emitFile(name: String, path: String, size: Long) = emit("fileOpened", JSObject().put("name", name).put("path", path).put("size", size), true)

    /**
     * {mcc, token} → {path, name, size}, to be given back with releaseFile: a country's list of towers from OpenCelliD, which lets
     * no web page read its files. The server and the form of the address are fixed here. What it answers instead of a file (a
     * wrong token) is a file too: the page reads it.
     */
    @PluginMethod
    fun downloadTowers(call: PluginCall) {
        val mcc = call.getString("mcc") ?: ""; val token = call.getString("token") ?: ""
        if (!Regex("[0-9]{3}").matches(mcc) || !Regex("[A-Za-z0-9._-]{1,200}").matches(token)) { call.reject("this is not an OpenCelliD token"); return }
        Thread {
            var folder: File? = null
            try {
                val dir = MainActivity.newFolder(context); folder = dir
                val dest = File(dir, "$mcc.csv.gz")
                val c = connect(URL("https://opencellid.org/ocid/downloads?token=$token&type=mcc&file=$mcc.csv.gz"))
                try {
                    c.connectTimeout = 30_000; c.readTimeout = 60_000; c.useCaches = false      // the address holds the token
                    c.setRequestProperty("User-Agent", "Unidentified")                          // the default one names the model of the phone
                    c.setRequestProperty("Accept-Encoding", "identity")
                    if (c.responseCode != 200) throw Refused("HTTP ${c.responseCode}")
                    c.inputStream.use { i -> dest.outputStream().use { o ->
                        val buf = ByteArray(256 * 1024); var total = 0L
                        while (true) {
                            val n = i.read(buf); if (n < 0) break
                            total += n; if (total > MAX_LIST || context.cacheDir.usableSpace < KEEP_FREE) throw Refused("not enough free storage")
                            o.write(buf, 0, n)
                        }
                    } }
                } finally { c.disconnect() }
                call.resolve(JSObject().put("path", dest.absolutePath).put("name", dest.name).put("size", dest.length()))
            } catch (e: Exception) {
                folder?.let(MainActivity::release)
                call.reject(if (e is Refused) e.message else "no connection to opencellid.org")      // Java's own messages may hold the address, and with it the token
            }
        }.start()
    }

    private class Refused(message: String) : IOException(message)

    companion object {
        private const val MAX_LIST = 1024L * 1024 * 1024
        private const val KEEP_FREE = 300L * 1024 * 1024
        /** Replaced by the tests. */
        internal var connect: (URL) -> HttpURLConnection = { it.openConnection() as HttpURLConnection }
    }

    /** The page has read the file: a sysdiagnose holds far more than cells and must not stay in the cache. */
    @PluginMethod
    fun releaseFile(call: PluginCall) {
        try { call.getString("path")?.let { MainActivity.folderOf(MainActivity.inbox(context), it) }?.let(MainActivity::release) } catch (e: Exception) { /* a path that cannot be resolved */ }
        call.resolve()
    }
}
