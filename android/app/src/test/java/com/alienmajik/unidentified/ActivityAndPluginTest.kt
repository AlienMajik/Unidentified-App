package com.alienmajik.unidentified

import android.Manifest
import android.app.ActivityManager
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.ComponentName
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.content.pm.ProviderInfo
import android.database.MatrixCursor
import android.location.LocationManager
import android.net.Uri
import android.os.Looper
import android.webkit.ServiceWorkerClient
import android.webkit.ServiceWorkerController
import android.provider.OpenableColumns
import com.getcapacitor.JSObject
import com.getcapacitor.PluginCall
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements
import org.robolectric.shadows.ShadowDialog
import org.robolectric.shadows.ShadowWebView
import java.io.File

/** What the page would receive for one call. Listener calls are answered many times. */
private class Call(method: String, data: String = "{}") : PluginCall(null, "CellCapture", method, method, JSObject(data)) {
    val answers = ArrayList<JSObject>(); var code: String? = null; var message: String? = null; var failed = false
    override fun resolve(data: JSObject) { synchronized(answers) { answers.add(data) } }
    override fun resolve() = resolve(JSObject())
    override fun reject(msg: String?, code: String?, ex: Exception?, data: JSObject?) { message = msg; this.code = code; failed = true }
    val done get() = failed || synchronized(answers) { answers.isNotEmpty() }
}

/** Capacitor registers itself here when the page starts; Robolectric's WebView has no such part. */
@Implements(ServiceWorkerController::class)
class NoServiceWorkers {
    @Suppress("DEPRECATION") private object None : ServiceWorkerController() { override fun getServiceWorkerWebSettings() = throw UnsupportedOperationException(); override fun setServiceWorkerClient(client: ServiceWorkerClient?) {} }
    companion object { @JvmStatic @Implementation fun getInstance(): ServiceWorkerController = None }
}

/** Notes what the activity asks of the system about its picture in the list of recent apps. */
@Implements(className = "android.app.ActivityClient")
class RecentsPicture {
    companion object { var allowed: Boolean? = null }
    @Implementation fun setRecentsScreenshotEnabled(token: android.os.IBinder?, enabled: Boolean) { allowed = enabled }
}

/** Another app that shares files with awkward names. */
class OtherApp : ContentProvider() {
    companion object { var name: String? = "a.csv"; var body = "x"; var size = -1L }
    override fun onCreate() = true
    override fun query(uri: Uri, p: Array<out String>?, s: String?, a: Array<out String>?, o: String?) = MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME)).apply { addRow(arrayOf(name)) }
    override fun getType(uri: Uri) = "text/csv"
    override fun insert(uri: Uri, v: ContentValues?): Uri? = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
}

@RunWith(RobolectricTestRunner::class)
@Config(shadows = [NoServiceWorkers::class, RecentsPicture::class])
class ActivityAndPluginTest {
    private lateinit var activity: ActivityController<MainActivity>
    private val plugin get() = activity.get().bridge.getPlugin("CellCapture").instance as CellCapturePlugin
    private val shadow get() = shadowOf(app as Application)
    private val lm get() = app.getSystemService(Context.LOCATION_SERVICE) as LocationManager

    @Before fun setUp() {
        ShadowWebView.setCurrentWebViewPackage(PackageInfo().apply { packageName = "com.google.android.webview"; versionName = "140.0" })
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_TELEPHONY, true); shadowOf(lm).setLocationEnabled(true)
        Robolectric.buildContentProvider(OtherApp::class.java).create(ProviderInfo().apply { authority = "com.example.other" })
        shadowOf(app.contentResolver).registerInputStreamSupplier(Uri.parse("content://com.example.other/1")) { OtherApp.body.byteInputStream() }
        OtherApp.name = "a.csv"
    }
    @After fun tearDown() { if (::activity.isInitialized) quiet { activity.destroy() }; CellCaptureService.sink = null; CellCaptureService.stateSink = null; CellCaptureService.stopping = false; MainActivity.inbox(app).deleteRecursively() }
    private fun quiet(f: () -> Unit) { try { f() } catch (e: Exception) { } }

    private fun open(i: Intent = Intent(Intent.ACTION_MAIN)) { activity = Robolectric.buildActivity(MainActivity::class.java, i).setup(); settle() }
    /** Copying and plugin calls run on their own threads and answer through the main one. Waits for [until], or a moment to see that nothing comes. */
    private fun settle(until: (() -> Boolean)? = null) {
        val end = System.nanoTime() + if (until == null) 250_000_000L else 5_000_000_000L
        do { shadowOf(Looper.getMainLooper()).idle(); Thread.sleep(10) } while (until?.invoke() != true && System.nanoTime() < end)
    }
    private fun call(method: String, data: String = "{}") = Call(method, data).also { c -> activity.get().bridge.callPluginMethod("CellCapture", method, c); settle { c.done } }
    private fun share(uri: String, action: String = Intent.ACTION_SEND) = Intent(action).apply { if (action == Intent.ACTION_SEND) { type = "text/csv"; putExtra(Intent.EXTRA_STREAM, Uri.parse(uri)) } else data = Uri.parse(uri) }
    private fun opened(nothing: Boolean = false) = Call("addListener", """{"eventName":"fileOpened"}""").also { c -> activity.get().bridge.callPluginMethod("CellCapture", "addListener", c); if (nothing) settle() else settle { c.done } }

    // ---------- shared files ----------

    @Test fun `a shared file waits for the page and is deleted when the page has read it`() {
        open(share("content://com.example.other/1")); val c = opened(); val f = File(c.answers.single().getString("path")!!)
        assertEquals("a.csv", c.answers[0].getString("name")); assertEquals("x", f.readText()); assertEquals(1L, c.answers[0].getLong("size"))
        assertFalse(call("releaseFile", """{"path":"${f.path}"}""").failed); assertFalse(f.exists())
    }

    @Test fun `a second share leaves the first alone until the page gives it back`() {
        open(share("content://com.example.other/1")); val c = opened(); val first = File(c.answers.single().getString("path")!!); assertTrue(first.exists())
        OtherApp.name = "b.csv"; activity.newIntent(share("content://com.example.other/1")); settle { c.answers.size == 2 }
        assertEquals("b.csv", c.answers[1].getString("name")); assertTrue("the page may still be reading it, or have it in its queue", first.exists())
        call("releaseFile", """{"path":"${first.path}"}"""); assertFalse(first.exists()); assertTrue(File(c.answers[1].getString("path")!!).exists())
    }

    @Test fun `a start deletes what an import that never finished has left behind`() {
        val old = File(MainActivity.inbox(app), "1/old.csv").apply { parentFile!!.mkdirs(); writeText("x") }
        open(share("content://com.example.other/1")); val c = opened(); settle { !old.exists() }
        assertFalse(old.exists()); assertTrue("but not the file it was started with", File(c.answers.single().getString("path")!!).exists())
    }

    @Test fun `a new page in the same process does not keep the copies of the one before`() {
        open(share("content://com.example.other/1")); val f = File(opened().answers.single().getString("path")!!); assertTrue(f.exists())
        activity.destroy(); open(share("content://com.example.other/1")); opened(); settle { !f.exists() }; assertFalse(f.exists())
    }

    @Test fun `hostile names stay inside their own folder`() {
        for (n in listOf("../../shared_prefs/capture.xml", "..", "", "/etc/hosts", "a\u0000b\n<img>.csv", "x".repeat(100_000), null)) {
            OtherApp.name = n; open(share("content://com.example.other/1")); val c = opened(); val f = File(c.answers.single().getString("path")!!)
            assertTrue("$n", f.name.matches(Regex("[A-Za-z0-9_+-][A-Za-z0-9._+-]{0,119}"))); assertEquals(MainActivity.inbox(app).canonicalFile, f.canonicalFile.parentFile!!.parentFile)
            activity.destroy()
        }
    }

    @Test fun `links to paths and to this app's own files are refused`() {
        val own = File(app.filesDir, "secret.txt").apply { writeText("secret") }
        for (u in listOf("file://${own.path}", "content://${app.packageName}.fileprovider/x", "content://0@${app.packageName}.fileprovider/x", "https://example.org/a.csv", "content:nothing"))
            for (a in listOf(Intent.ACTION_SEND, Intent.ACTION_VIEW)) { open(share(u, a)); assertTrue("$a $u", opened(nothing = true).answers.isEmpty()); activity.destroy() }
    }

    @Test fun `a malformed extra and a text share are survived`() {
        open(Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, "not a link").putExtra(Intent.EXTRA_TEXT, "time,cell"))
        val c = opened(); assertEquals("shared-text.txt", c.answers.single().getString("name")); assertEquals("time,cell", File(c.answers[0].getString("path")!!).readText())
    }

    @Test fun `reopening from the recent apps does not import again`() {
        open(share("content://com.example.other/1").addFlags(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY)); assertTrue(opened(nothing = true).answers.isEmpty())
    }

    // Only the decision is tested, with nothing deleted: these tests run on the real disk of the computer, and a mistake in it must not cost files there
    @Test fun `only the folder of a share is ever released`() {
        val inbox = MainActivity.inbox(app); val ok = File(inbox, "1/a.csv")
        assertEquals(File(inbox, "1").canonicalFile, MainActivity.folderOf(inbox, ok.path))
        for (p in listOf("", "/", ".", "..", "a.csv", "1/a.csv", "$inbox", "$inbox/", "$inbox/a.csv", "$inbox/1/2/a.csv", "$inbox/../../files/sub/keep.txt", "$inbox/1/../../x/y", "${app.filesDir}/sub/keep.txt", "${inbox}2/1/a.csv"))
            assertNull(p, MainActivity.folderOf(inbox, p))
    }

    // ---------- the page ends, the capture does not ----------

    /** Android tells the page's client that the process that draws it is gone. False would end this process, and the capture in it. */
    private fun pageEnds() = activity.get().bridge.let { it.webViewClient.onRenderProcessGone(it.webView, null) }

    @Test fun `a page that ends in the background closes the activity, and the capture writes to its buffer`() {
        open(); CellCaptureService.sink = { }; activity.pause().stop()
        assertTrue("an unanswered call ends the app", pageEnds()); assertTrue(activity.get().isFinishing); assertNull(CellCaptureService.sink); assertNull("nothing to ask in the background", ShadowDialog.getLatestDialog())
    }

    @Test fun `a page that ends on screen is built again once, then the user is asked`() {
        open(share("content://com.example.other/1")); val f = File(opened().answers.single().getString("path")!!); assertTrue(f.exists()); CellCaptureService.sink = { }
        val first = activity.get(); assertTrue(pageEnds()); settle { !f.exists() }
        assertFalse(first.isFinishing); assertTrue("built again", first.isDestroyed || first.isChangingConfigurations); assertNull(ShadowDialog.getLatestDialog())
        assertNull(CellCaptureService.sink); assertFalse("the file that may have ended it is not kept or read again", f.exists())
        quiet { activity.destroy() }; open(); CellCaptureService.sink = { }; assertTrue(pageEnds()); settle()
        val d = ShadowDialog.getLatestDialog(); assertNotNull("twice within a minute: no endless loop", d); assertTrue(d.isShowing); assertFalse(activity.get().isFinishing); assertNull("readings go to the buffer while the question stands", CellCaptureService.sink)
    }

    // ---------- what others can see or change ----------

    @Test fun `another app cannot join this app's task, and the web view sends no statistics`() {
        val i = app.packageManager.getActivityInfo(ComponentName(app, MainActivity::class.java), 0); assertTrue("taskAffinity: ${i.taskAffinity}", i.taskAffinity.isNullOrEmpty())
        val a = app.packageManager.getApplicationInfo(app.packageName, PackageManager.GET_META_DATA); assertTrue("MetricsOptOut", a.metaData?.getBoolean("android.webkit.WebView.MetricsOptOut") == true)
    }

    @Test fun `the list of recent apps gets no picture of the last screen`() { RecentsPicture.allowed = null; open(); assertEquals(false, RecentsPicture.allowed) }

    // ---------- plugin ----------

    @Test fun `start needs a radio, the permission and location switched on`() {
        val tm = shadowOf(app.getSystemService(Context.TELEPHONY_SERVICE) as android.telephony.TelephonyManager); tm.setActiveModemCount(0)
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_TELEPHONY, false); open(); assertEquals("NO_RADIO", call("start").code)
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_TELEPHONY, true)
        shadow.grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.POST_NOTIFICATIONS); shadowOf(lm).setLocationEnabled(false)
        assertEquals("LOCATION_OFF", call("start").code); assertNull(shadow.nextStartedService)
    }

    @Test fun `a tablet with a modem for data only can capture, though it does not call itself a phone`() {
        shadowOf(app.packageManager).setSystemFeature(PackageManager.FEATURE_TELEPHONY, false)
        shadowOf(app.getSystemService(Context.TELEPHONY_SERVICE) as android.telephony.TelephonyManager).setActiveModemCount(1)
        shadow.grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.POST_NOTIFICATIONS); open()
        shadowOf(lm).setLocationEnabled(false); assertEquals("LOCATION_OFF", call("start").code)
    }

    @Test fun `a list of towers is fetched from OpenCelliD, and only from there`() {
        class Fake(url: java.net.URL, val status: Int, val body: () -> java.io.InputStream) : java.net.HttpURLConnection(url) {
            override fun connect() { }; override fun disconnect() { }; override fun usingProxy() = false
            override fun getResponseCode() = status; override fun getInputStream() = body()
        }
        val before = CellCapturePlugin.connect; val asked = ArrayList<java.net.HttpURLConnection>(); val box = MainActivity.inbox(app); fun left() = box.listFiles()?.size ?: 0
        fun answer(status: Int, body: () -> java.io.InputStream) { CellCapturePlugin.connect = { Fake(it, status, body).also(asked::add) } }
        fun fetch(mcc: String, token: String) = call("downloadTowers", JSObject().put("mcc", mcc).put("token", token).toString())
        try {
            open(); answer(200) { "list".byteInputStream() }
            for ((mcc, token) in listOf("" to "pk.1", "31" to "pk.1", "3100" to "pk.1", "310" to "", "310" to "a&file=x", "310" to "a b", "310" to "a/../b"))
                assertEquals("$mcc $token", "this is not an OpenCelliD token", fetch(mcc, token).message)
            assertEquals("nothing is sent for them", 0, asked.size)
            val ok = fetch("310", "pk.a1-_").answers.single(); val f = File(ok.getString("path")!!); val c = asked.single()
            assertEquals("https://opencellid.org/ocid/downloads?token=pk.a1-_&type=mcc&file=310.csv.gz", c.url.toString()); assertEquals("Unidentified", c.getRequestProperty("User-Agent")); assertFalse(c.useCaches)
            assertEquals("list", f.readText()); assertEquals("310.csv.gz", ok.getString("name")); assertEquals(4L, ok.getLong("size")); assertEquals(1, left())
            call("releaseFile", JSObject().put("path", f.path).toString()); assertEquals(0, left())
            answer(503) { "x".byteInputStream() }; assertEquals("HTTP 503", fetch("310", "pk.1").message)
            answer(200) { throw java.io.FileNotFoundException("https://opencellid.org/?token=pk.1") }; assertEquals("the address stays out of the message", "no connection to opencellid.org", fetch("310", "pk.1").message)
            answer(200) { object : java.io.InputStream() { var n = 0; override fun read(): Int = if (n++ < 9) 65 else throw java.io.IOException("reset"); override fun read(b: ByteArray, off: Int, len: Int): Int { b[off] = read().toByte(); return 1 } } }
            assertEquals("no connection to opencellid.org", fetch("310", "pk.1").message); assertEquals("nothing is left of a download that broke off", 0, left())
        } finally { CellCapturePlugin.connect = before }
    }

    @Test fun `the settings of a running capture can be changed with location off`() {
        shadow.grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.POST_NOTIFICATIONS); open()
        val s = Robolectric.buildService(CellCaptureService::class.java, Intent()).create().startCommand(0, 1)
        try { shadowOf(lm).setLocationEnabled(false); Call("start", """{"buffer":false}""").let { activity.get().bridge.callPluginMethod("CellCapture", "start", it); settle(); assertNull(it.code) }
            assertFalse("\"keep no history\" must reach the service", shadow.nextStartedService.getBooleanExtra("buffer", true)) } finally { s.destroy() }
    }

    @Test fun `start answers only when the service runs, and says why it does not`() {
        shadow.grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.POST_NOTIFICATIONS); open()
        val c = Call("start", """{"intervalMs":10000,"alerts":false,"buffer":false}"""); activity.get().bridge.callPluginMethod("CellCapture", "start", c); settle(); assertFalse("not yet", c.done)
        val i = shadow.nextStartedService; assertEquals(10_000L, i.getLongExtra("intervalMs", 0)); assertFalse(i.getBooleanExtra("alerts", true)); assertFalse(i.getBooleanExtra("buffer", true))
        CellCaptureService.stateSink!!(true, ""); assertTrue(c.answers.single().getBool("running")!!)
        val d = Call("start"); activity.get().bridge.callPluginMethod("CellCapture", "start", d); settle(); CellCaptureService.stateSink!!(false, "REFUSED"); assertEquals("REFUSED", d.code)
    }

    @Test fun `start and status say when notifications are off`() {
        shadow.grantPermissions(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.POST_NOTIFICATIONS); open()
        val nm = shadowOf(app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
        for (on in listOf(true, false)) {
            nm.setNotificationsEnabled(on); assertEquals(on, call("status").answers.single().optBoolean("notifications", !on))
            val c = Call("start"); activity.get().bridge.callPluginMethod("CellCapture", "start", c); settle(); CellCaptureService.stateSink!!(true, ""); assertEquals(on, c.answers.single().optBoolean("notifications", !on))
        }
        // one kind alone, as "Turn off" under a long press on a notification does it: Android keeps that for an existing channel
        nm.setNotificationsEnabled(true); val real = app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        for (id in listOf(CellCaptureService.CHANNEL, CellCaptureService.ALERT_CHANNEL)) {
            real.getNotificationChannel(id).importance = NotificationManager.IMPORTANCE_NONE; assertFalse(id, call("status").answers.single().optBoolean("notifications", true))
            real.getNotificationChannel(id).importance = NotificationManager.IMPORTANCE_LOW; assertTrue(id, call("status").answers.single().optBoolean("notifications", false))
        }
    }

    @Test fun `buffered readings come first, then live ones, and the file is gone`() {
        CellCaptureService.bufferFile(app).writeText("{\"cid\":1}\n{\"cid\":2}\n{\"cid\":3"); open()
        assertNull("nothing is taken before the page asks", CellCaptureService.sink); assertTrue(CellCaptureService.bufferFile(app).exists())
        val c = Call("addListener", """{"eventName":"reading"}"""); activity.get().bridge.callPluginMethod("CellCapture", "addListener", c); settle()
        CellCaptureService.sink!!(JSObject("{\"cid\":4}")); settle()
        assertEquals(listOf(1, 2, 4), c.answers.map { it.getInteger("cid") }); assertEquals(emptyList<String>(), app.filesDir.list()!!.filter { it.startsWith("capture-buffer") })
        activity.destroy(); assertNull("back to the buffer once the page is gone", CellCaptureService.sink)
    }

    @Test fun `forget removes everything the native side kept`() {
        open(share("content://com.example.other/1")); opened(); CellCaptureService.bufferFile(app).writeText("{}"); CellCaptureService.prefs(app).edit().putString("bssidSalt", "00").commit()
        shadow.grantPermissions(Manifest.permission.POST_NOTIFICATIONS); val nm = app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager; call("notify", """{"id":1001,"title":"cell 12345"}"""); assertEquals(1, shadowOf(nm).size())
        assertFalse(call("forget", """{"all":false}""").failed); assertFalse(CellCaptureService.bufferFile(app).exists()); assertFalse(MainActivity.inbox(app).exists()); assertTrue(CellCaptureService.prefs(app).all.isEmpty())
        assertEquals("notifications name cells", 0, shadowOf(nm).size()); val w = shadowOf(activity.get().bridge.webView); assertTrue("map tiles", w.wasClearCacheCalled() && w.didClearCacheIncludeDiskFiles())
        val am = shadowOf(app.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager); assertFalse("settings and lists stay", am.isApplicationUserDataCleared)
        assertNotNull("a capture ends, too", shadow.nextStoppedService); call("forget", """{"all":true}"""); assertTrue(am.isApplicationUserDataCleared)
    }

    @Test fun `no reading reaches the page after the answer to stop`() {
        open(); val c = Call("addListener", """{"eventName":"reading"}"""); activity.get().bridge.callPluginMethod("CellCapture", "addListener", c); settle()
        CellCaptureService.sink!!(JSObject("{\"cid\":1}")); settle { c.answers.size == 1 }; assertEquals(1, c.answers.size)
        call("stop"); CellCaptureService.sink!!(JSObject("{\"cid\":2}")); settle(); assertEquals(1, c.answers.size)
        CellCaptureService.stopping = false; CellCaptureService.sink!!(JSObject("{\"cid\":3}")); settle { c.answers.size == 2 }; assertEquals(3, c.answers[1].getInteger("cid"))
    }

    @Test fun `alerts are posted as text and without the permission reported as not shown`() {
        shadow.grantPermissions(Manifest.permission.POST_NOTIFICATIONS); open(); val nm = app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        assertTrue(call("notify", """{"id":1001,"title":"<b>T</b>","body":"B"}""").answers.single().getBool("shown")!!)
        assertEquals("<b>T</b>", shadowOf(nm).getNotification(1001).extras.getCharSequence("android.title").toString())
        shadowOf(nm).setNotificationsEnabled(false); assertFalse(call("notify").answers.single().getBool("shown")!!)
    }

    @Test fun `an alert with neutral text may be read on the lock screen, one with details may not`() {
        shadow.grantPermissions(Manifest.permission.POST_NOTIFICATIONS); open(); val nm = shadowOf(app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
        call("notify", """{"id":1001,"title":"Unidentified","body":"Urgent","public":true}"""); assertEquals(Notification.VISIBILITY_PUBLIC, nm.getNotification(1001).visibility)
        call("notify", """{"id":1002,"title":"T","body":"B"}"""); assertEquals(Notification.VISIBILITY_PRIVATE, nm.getNotification(1002).visibility)
    }

    @Test fun `an alert the service raised itself reaches the page once`() {
        CellCaptureService.said = org.json.JSONObject("""{"title":"Dropped to 2G","body":"B","t":5}"""); open()
        assertEquals("Dropped to 2G", call("status").answers.single().getJSONObject("alert").getString("title")); assertFalse(call("status").answers.single().has("alert"))
        CellCaptureService.said = org.json.JSONObject("""{"title":"T"}"""); call("forget"); assertNull("nor after the user has deleted everything", CellCaptureService.said)
    }

    @Test fun `settings pages open and vibrate accepts any length`() {
        open(); for (m in listOf("openAirplaneSettings", "open2GSettings", "openLocationSettings", "openAppSettings")) { assertFalse(m, call(m).failed); assertNotNull(m, shadow.nextStartedActivity) }
        for (ms in listOf(-5, 0, 500, Int.MAX_VALUE)) assertFalse(call("vibrate", """{"ms":$ms}""").failed)
    }

    @Test fun `stop and status answer`() { open(); assertFalse(call("status").answers.single().getBool("running")!!); assertFalse(call("stop").failed) }
}
