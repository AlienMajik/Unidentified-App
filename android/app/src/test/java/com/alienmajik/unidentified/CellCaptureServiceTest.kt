package com.alienmajik.unidentified

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.location.Location
import android.location.LocationManager
import android.net.wifi.WifiManager
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.telephony.CellInfo
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ServiceController
import org.robolectric.annotation.Config
import org.robolectric.util.ReflectionHelpers
import java.time.Duration

/** Runs the real service on Android 16 framework code; only the modem, the clock and the system server are stand-ins. */
@RunWith(RobolectricTestRunner::class)
@Config(shadows = [SimTelephony::class])
class CellCaptureServiceTest {
    private val got = ArrayList<JSONObject>(); private val states = ArrayList<String>()
    private lateinit var service: ServiceController<CellCaptureService>
    private val nm get() = shadowOf(app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
    private val lm get() = app.getSystemService(Context.LOCATION_SERVICE) as LocationManager

    @Before fun setUp() {
        shadowOf(app as Application).grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.POST_NOTIFICATIONS)
        shadowOf(lm).setLocationEnabled(true); shadowOf(lm).setProviderEnabled(LocationManager.GPS_PROVIDER, true)
        CellCaptureService.sink = { got.add(it) }; CellCaptureService.stateSink = { on, why -> states.add("$on $why".trim()) }
        SystemClock.setCurrentTimeMillis(SystemClock.currentThreadTimeMillis() + 3_600_000)   // an hour after boot
    }
    @After fun tearDown() { if (::service.isInitialized && CellCaptureService.running) service.destroy(); CellCaptureService.sink = null; CellCaptureService.stateSink = null; CellCaptureService.stopping = false; CellCaptureService.bufferFile(app).delete() }

    private fun start(interval: Long = 5000, alerts: Boolean = true, buffer: Boolean = true, hidden: String? = "") {
        service = Robolectric.buildService(CellCaptureService::class.java, Intent().putExtra("intervalMs", interval).putExtra("alerts", alerts).putExtra("buffer", buffer).apply { if (hidden != null) putExtra("hidden", hidden) }).create().startCommand(0, 1)
        pass(0)
    }
    private fun pass(ms: Long) = shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(ms))
    @Suppress("DEPRECATION") private fun listeners() = shadowOf(lm).getLocationUpdateListeners(LocationManager.GPS_PROVIDER).size
    private fun texts() = nm.allNotifications.map { "${it.extras.getCharSequence("android.title")} ${it.extras.getCharSequence("android.text")} ${it.extras.getCharSequence("android.bigText")} ${it.publicVersion ?: ""}" }
    private fun titles() = nm.allNotifications.map { it.extras.getCharSequence("android.title").toString() }

    @Test fun `one reading per SIM, each with its own neighbours`() {
        val (a, b) = sims(11, 12)
        a.cells = listOf(lte(1000), lte(NA, reg = false, tac = NA), lte(NA, reg = false, tac = NA))
        b.cells = listOf(nr(2000), lte(NA, reg = false, tac = NA))
        start()
        assertEquals(listOf("4G 262-01-100-1000", "5G 262-01-200-2000"), got.map { it.cell() })
        assertEquals(listOf(0, 1), got.map { it.getInt("slot") }); assertEquals(listOf(2, 1), got.map { it.getJSONArray("neighbors").length() })
        assertEquals(listOf("true"), states)
    }

    @Test fun `the modem's previous answer is not a new reading`() {
        val (a) = sims(11); a.cells = listOf(lte(1000))
        start(); pass(20_000); assertEquals("the same time stamp and content", 1, got.size)
        a.cells = listOf(lte(1000)); pass(5000); assertEquals("a new measurement of the same cell counts", 2, got.size)
        a.cells = listOf(lte(999, at = nowNanos() - 60_000_000_000)); pass(5000); assertEquals("an answer from before the last one does not", 2, got.size)
    }

    @Test fun `a reading carries the time it was measured`() {
        val (a) = sims(11); a.cells = listOf(lte(1000, at = nowNanos() - 40_000_000_000))
        val now = System.currentTimeMillis(); start()
        assertEquals(now - 40_000.0, got[0].getLong("t").toDouble(), 1500.0)
    }

    @Test fun `a modem without usable time stamps still delivers`() {
        val (a) = sims(11)
        for ((i, at) in listOf(0L, 5L, Long.MAX_VALUE).withIndex()) { a.cells = listOf(lte(1000 + i, at = at)); if (i == 0) start() else pass(5000); assertEquals(i + 1, got.size) }
        val now = System.currentTimeMillis(); assertEquals(now.toDouble(), got.last().getLong("t").toDouble(), 6000.0)
    }

    @Test fun `aggregated carriers and an unregistered list give one or no reading`() {
        val (a) = sims(11)
        a.cells = listOf(lte(5, status = CellInfo.CONNECTION_UNKNOWN), lte(6), lte(7, status = CellInfo.CONNECTION_SECONDARY_SERVING))
        start(); assertEquals(listOf("4G 262-01-100-6"), got.map { it.cell() })
        assertEquals("other registered cells are not neighbours", 0, got[0].getJSONArray("neighbors").length())
        a.cells = listOf(lte(8, reg = false)); pass(5000); assertEquals(1, got.size)
    }

    @Test fun `a serving cell without an operator takes the network the SIM is registered with`() {
        val (a) = sims(11); a.cells = listOf(lte(1000, mcc = null, mnc = null)); start(); assertEquals("unknown network: no reading", 0, got.size)
        a.setNetworkOperator("310260"); a.cells = listOf(lte(1000, mcc = null, mnc = null)); pass(5000)
        assertEquals("4G 310-260-100-1000", got.single().cell())
    }

    @Test fun `an answer of the modem that comes after the page has said stop is dropped, until the next start`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start(); assertEquals(1, got.size)
        CellCaptureService.stopping = true; a.cells = listOf(lte(1001)); pass(5000); assertEquals("still running, but the page has erased everything", 1, got.size)
        CellCaptureService.sink = null; a.cells = listOf(lte(1002)); pass(5000); assertFalse("nor into the buffer", CellCaptureService.bufferFile(app).exists())
        service.withIntent(Intent(CellCaptureService.ACTION_STOP)).startCommand(0, 2); assertTrue("a stop does not take it back", CellCaptureService.stopping)
        CellCaptureService.sink = { got.add(it) }; service.withIntent(Intent()).startCommand(0, 3); a.cells = listOf(lte(1003)); pass(5000); assertEquals("4G 262-01-100-1003", got.last().cell())
    }

    @Test fun `modem errors fall back to the system's list, which does not name the SIM`() {
        for (s in sims(11, 12)) s.cells = null
        shadowOf(telephony).setAllCellInfo(listOf(lte(1000), lte(2000, mnc = "02"), lte(NA, reg = false)))
        start(); assertEquals(setOf("4G 262-01-100-1000", "4G 262-02-100-2000"), got.map { it.cell() }.toSet()); assertEquals("not twice, although both SIMs fail", 2, got.size)
        assertFalse("nobody knows whose neighbours these are", got.any { it.has("neighbors") })
        // SIM 1 (LTE) loses service: SIM 2's GSM cell moves up in the list, which must not look like a fallback to 2G
        shadowOf(telephony).setAllCellInfo(listOf(gsm(3000, mnc = "03"))); pass(5000)
        assertEquals("2G 262-03-50-3000", got.last().cell()); assertFalse("Dropped to 2G" in titles())
    }

    @Test fun `before Android 10 the list itself is the measurement`() {
        ReflectionHelpers.setStaticField(android.os.Build.VERSION::class.java, "SDK_INT", 28)
        try { shadowOf(telephony).setAllCellInfo(listOf(lte(1000), lte(NA, reg = false))); start(); assertEquals("4G 262-01-100-1000", got.single().cell()); assertEquals(1, got[0].getJSONArray("neighbors").length()) }
        finally { service.destroy(); ReflectionHelpers.setStaticField(android.os.Build.VERSION::class.java, "SDK_INT", 36) }
    }

    @Test fun `a cell change between two samples is recorded at once, a reject once per cell and cause`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start(interval = 60_000); got.clear()
        pass(1000); a.setServiceState(serviceState(lteId(1000), true)); pass(0); assertEquals("the cell we know", 0, got.size)
        a.setServiceState(serviceState(lteId(4242, tac = 9901), true)); pass(0)
        assertEquals("4G 262-01-9901-4242", got.single().cell()); assertFalse(got[0].has("rssi")); assertFalse(got[0].has("neighbors")); got.clear()
        pass(1000); assertEquals("the older answer of the modem does not undo it", 0, got.size)
        repeat(3) { a.setServiceState(serviceState(lteId(4242, tac = 9901), false, 15)); pass(200) }
        assertEquals(15, got.single().getInt("reject")); assertEquals("4G 262-01-9901-4242", got[0].cell())
        a.setServiceState(serviceState(lteId(4242, tac = 9901), false, 3)); pass(0); assertEquals(3, got.last().getInt("reject")); assertEquals(2, got.size)
        a.setServiceState(serviceState(null, false, 3)); a.setServiceState(serviceState(lteId(NA), false, 3)); a.setServiceState(serviceState(lteId(4242, tac = 9901), false, 0)); pass(0)
        assertEquals("no cell or no cause: nothing to report", 2, got.size)
        service.destroy(); a.setServiceState(serviceState(lteId(77), true)); pass(0); assertEquals("not listening any more", 2, got.size)
    }

    @Test fun `a fall to 2G alerts once, and not with alerts off`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start()
        repeat(3) { a.cells = listOf(gsm(60 + it)); pass(5000); a.cells = listOf(lte(1000)); pass(5000) }
        assertEquals(1, titles().count { it == "Dropped to 2G" }); assertEquals(7, got.size); service.destroy(); nm.setNotificationsEnabled(true)
        (app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).cancelAll()
        a.cells = listOf(lte(1000)); start(alerts = false); a.cells = listOf(gsm(70)); pass(5000); assertFalse("Dropped to 2G" in titles())
    }

    @Test fun `an alert tells the lock screen nothing unless the user allows it, and the page gets its text`() {
        val telling = Regex("2G|4G|GSM|cell|network", RegexOption.IGNORE_CASE)
        for (hidden in listOf(null, "Dringend")) {      // null: nobody has said anything yet, as after an update of the app
            val (a) = sims(11); a.cells = listOf(lte(1000)); start(hidden = hidden); a.cells = listOf(gsm(60)); pass(5000)
            val alert = nm.getNotification(100); assertNotNull(alert); assertFalse(texts().toString(), texts().any(telling::containsMatchIn)); assertEquals(Notification.VISIBILITY_PUBLIC, alert.visibility)
            assertTrue("it still says that it is urgent", alert.extras.getCharSequence("android.text").toString().let { if (hidden == null) it.startsWith("Urgent") else it == hidden })
            assertEquals("Dropped to 2G", CellCaptureService.said?.getString("title")); assertEquals("the page is told that there is something to fetch", "true", states.last()); CellCaptureService.said = null; service.destroy(); (app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager).cancelAll()
        }
        val (a) = sims(11); a.cells = listOf(lte(1000)); start(); a.cells = listOf(gsm(60)); pass(5000); assertEquals("with details the phone's own setting decides", Notification.VISIBILITY_PRIVATE, nm.getNotification(100).visibility)
    }

    @Test fun `the running notification is not for the lock screen and does not say what the app does`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start(); val telling = Regex("cell|network|watch", RegexOption.IGNORE_CASE)
        assertEquals(Notification.VISIBILITY_SECRET, nm.getNotification(1).visibility); assertFalse(texts().toString(), texts().any(telling::containsMatchIn))
        shadowOf(lm).setLocationEnabled(false); pass(5000); assertEquals(Notification.VISIBILITY_SECRET, nm.getNotification(1).visibility); assertFalse(texts().toString(), texts().any(telling::containsMatchIn))
        shadowOf(lm).setLocationEnabled(true); a.cells = emptyList(); pass(90_000); assertFalse(texts().toString(), texts().any(telling::containsMatchIn))
    }

    @Test fun `positions are attached only while they are current`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start()
        assertFalse(got[0].has("lat"))
        fun fix() = Location(LocationManager.GPS_PROVIDER).apply { latitude = 52.5; longitude = 13.4; accuracy = 8f; time = System.currentTimeMillis(); elapsedRealtimeNanos = nowNanos() }
        pass(1000); shadowOf(lm).simulateLocation(fix()); pass(0); a.cells = listOf(lte(1000)); pass(5000); assertEquals(52.5, got[1].getDouble("lat"), 1e-9)
        pass(180_000); a.cells = listOf(lte(1000)); pass(5000); assertFalse("three minutes later the phone can be anywhere", got.last().has("lat"))
    }

    @Test fun `it says so when nothing is recorded`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start(); states.clear()
        a.cells = emptyList(); pass(90_000); assertEquals(listOf("true NO_CELL"), states); assertTrue("Unidentified is paused" in titles()); states.clear()
        a.cells = listOf(lte(1000)); pass(10_000); assertEquals(listOf("true"), states); states.clear()
        shadowOf(lm).setLocationEnabled(false); pass(5000); assertEquals(listOf("true LOCATION_OFF"), states); assertEquals("LOCATION_OFF", CellCaptureService.paused)
        service.destroy(); assertEquals("false", states.last()); assertEquals("", CellCaptureService.paused)
    }

    @Test fun `readings wait in the buffer while the page is away, unless no history is kept`() {
        val (a) = sims(11); CellCaptureService.sink = null; a.cells = listOf(lte(1000)); start()
        val f = CellCaptureService.bufferFile(app); assertEquals("4G 262-01-100-1000", JSONObject(f.readLines().single()).cell()); service.destroy(); f.delete()
        a.cells = listOf(lte(1000)); start(buffer = false); assertFalse(f.exists())
    }

    @Test fun `a restart by the system keeps the settings`() {
        sims(11); start(interval = 30_000, alerts = false, buffer = false); service.destroy()
        val again = Robolectric.buildService(CellCaptureService::class.java).create(); again.get().onStartCommand(null, 0, 2); pass(0)
        assertTrue(CellCaptureService.running); assertTrue(nm.allNotifications.any { it.extras.getCharSequence("android.text").toString().startsWith("Sampling every 30s") })
        assertFalse(ReflectionHelpers.getField(again.get(), "alerts")); assertFalse(ReflectionHelpers.getField(again.get(), "buffer")); service = again
    }

    @Test fun `a refused start is reported to the page, a refused restart to the user`() {
        sims(11)
        service = Robolectric.buildService(CellCaptureService::class.java, Intent()).create(); shadowOf(service.get()).setThrowInStartForeground(SecurityException("no"))
        service.startCommand(0, 1); assertEquals(listOf("false REFUSED"), states); assertFalse(CellCaptureService.running)
        CellCaptureService.stateSink = null
        assertEquals(android.app.Service.START_NOT_STICKY, service.get().onStartCommand(null, 0, 2)); assertTrue("Unidentified has stopped" in titles())
        val n = nm.getNotification(2); assertEquals("an ended capture must not go unnoticed", Notification.VISIBILITY_PUBLIC, n.visibility); assertFalse(texts().toString(), texts().any(Regex("cell|network", RegexOption.IGNORE_CASE)::containsMatchIn))
    }

    @Test fun `a reboot since the last capture is reported once, with the time of the start of the phone`() {
        val (a) = sims(11); fun boots(n: Int) = Settings.Global.putInt(app.contentResolver, Settings.Global.BOOT_COUNT, n)
        boots(5); a.cells = listOf(lte(1000)); start(); assertFalse("the first capture knows of none", got[0].has("rebooted")); service.destroy()
        a.cells = listOf(lte(1000)); start(); assertFalse(got[1].has("rebooted")); service.destroy()
        boots(6); a.cells = listOf(lte(1000)); start(); assertEquals((System.currentTimeMillis() - SystemClock.elapsedRealtime()).toDouble(), got[2].getLong("rebooted").toDouble(), 2000.0)
        pass(1000); a.cells = listOf(lte(1000)); pass(5000); assertEquals(4, got.size); assertFalse(got[3].has("rebooted"))
    }

    @Test fun `an unknown battery level is left out`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start(); assertFalse(got[0].has("battery"))
        @Suppress("DEPRECATION") app.sendStickyBroadcast(Intent(Intent.ACTION_BATTERY_CHANGED).putExtra("level", 40).putExtra("scale", 50)); pass(1000); a.cells = listOf(lte(1000)); pass(5000); assertEquals(80, got[1].getInt("battery"))
    }

    @Test fun `a start that is already on its way survives a stop`() {
        sims(11); start(); service.get().onStartCommand(Intent().setAction(CellCaptureService.ACTION_STOP), 0, 2); assertEquals(2, shadowOf(service.get()).stopSelfId)
    }

    @Test fun `neither the Wi-Fi name nor its address leaves the service`() {
        @Suppress("DEPRECATION") val info = (app.getSystemService(Context.WIFI_SERVICE) as WifiManager).connectionInfo
        shadowOf(info).setBSSID("0a:11:22:33:44:55"); shadowOf(info).setSSID("Example net")
        val (a) = sims(11); a.cells = listOf(lte(1000)); start()
        val s = got[0].toString(); assertFalse(s.contains("Example") || s.contains("0a:11")); assertTrue(got[0].getString("wifiBssid").matches(Regex("[0-9a-f]{16}"))); assertTrue(got[0].getString("wifiSsid").matches(Regex("[0-9a-f]{16}")))
    }

    @Test fun `a strong unknown cell alerts although the service state names it before it is measured`() {
        val (a) = sims(11); CellCaptureService.sink = null; a.cells = listOf(lte(1000)); start(interval = 60_000)
        a.setServiceState(serviceState(lteId(4242, tac = 9901), true)); pass(0); assertFalse("no level yet", "Unknown strong cell" in titles())
        a.cells = listOf(lte(4242, tac = 9901, rsrp = -50)); pass(1000); assertTrue("Unknown strong cell" in titles())
    }

    @Test fun `one SIM that fails does not make the other one count twice`() {
        val (a, b) = sims(11, 12); b.cells = null
        val c = listOf(lte(1000), lte(NA, reg = false)); a.cells = c; shadowOf(telephony).setAllCellInfo(c); start()
        val d = listOf(lte(1000, rsrp = -91), lte(NA, reg = false)); a.cells = d; shadowOf(telephony).setAllCellInfo(d); pass(5000)
        assertEquals(got.toString(), 2, got.size); assertEquals("neighbours of the SIM that answered", listOf(1, 1), got.map { it.getJSONArray("neighbors").length() })
        // both fail, both SIMs in the same network: the list is read twice per round, each cell counts once
        got.clear(); a.cells = null; val e = listOf(lte(1000, rsrp = -92), lte(2000)); shadowOf(telephony).setAllCellInfo(e); pass(15_000)
        assertEquals(got.toString(), listOf("4G 262-01-100-1000", "4G 262-01-100-2000"), got.map { it.cell() })
    }

    @Test fun `location switched on again is not reported as no service`() {
        val (a) = sims(11); a.cells = listOf(lte(1000)); start()
        shadowOf(lm).setLocationEnabled(false); a.cells = emptyList(); pass(300_000); states.clear()
        shadowOf(lm).setLocationEnabled(true); a.cells = listOf(lte(1000)); pass(5000); assertEquals(listOf("true"), states)
    }

    @Test fun `stop from the notification ends everything it started`() {
        val (a) = sims(11); start(); assertEquals(1, listeners())
        assertEquals(android.app.Service.START_NOT_STICKY, service.get().onStartCommand(Intent().setAction(CellCaptureService.ACTION_STOP), 0, 2)); assertTrue(shadowOf(service.get()).isStoppedBySelf)
        service.destroy(); assertFalse(CellCaptureService.running); assertEquals(0, listeners()); assertEquals("false", states.last())
        a.cells = listOf(lte(1)); pass(60_000); assertEquals(0, got.size)
        assertFalse("wake lock released", org.robolectric.shadows.ShadowPowerManager.getLatestWakeLock().isHeld)
    }
}
