package com.alienmajik.unidentified

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.provider.OpenableColumns
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebView
import android.widget.Toast
import androidx.annotation.RequiresApi
import androidx.appcompat.app.AlertDialog
import androidx.core.content.IntentCompat
import androidx.lifecycle.Lifecycle
import com.getcapacitor.BridgeActivity
import com.getcapacitor.WebViewListener
import java.io.File
import java.io.IOException
import java.util.Collections
import java.util.Locale

class MainActivity : BridgeActivity() {
    companion object {
        private const val MAX_FILE = 4L * 1024 * 1024 * 1024      // a sysdiagnose is 200–800 MB
        private const val KEEP_FREE = 300L * 1024 * 1024
        /** Folders of shares that are being copied or that the page has not given back yet. Every share has its own, so two in a row do not mix. */
        private val inUse: MutableSet<String> = Collections.synchronizedSet(HashSet())
        fun inbox(ctx: Context) = File(ctx.cacheDir, "UnidentifiedInbox")
        /** The folder of one share, for a file that lies directly in it; null for every other path. What this returns is deleted. */
        fun folderOf(inbox: File, path: String): File? = File(path).takeIf { it.isAbsolute }?.canonicalFile?.parentFile?.takeIf { it.parentFile == inbox.canonicalFile }
        /** A folder of its own for one file; tidyInbox() leaves it alone until release(). */
        fun newFolder(ctx: Context): File { val job = System.nanoTime().toString(); inUse.add(job); return File(inbox(ctx), job).apply { mkdirs() } }
        /** Deletes the folder of one share. */
        fun release(folder: File) { inUse.remove(folder.name); folder.deleteRecursively() }
        /** When the page last ended on screen; the process outlives it. */
        private var goneAt = 0L
    }
    private var restored = false

    override fun onCreate(savedInstanceState: Bundle?) {
        restored = savedInstanceState != null      // recreated by the system: its launch intent was handled before
        registerPlugin(CellCapturePlugin::class.java)
        bridgeBuilder.addWebViewListener(object : WebViewListener() {
            @RequiresApi(26) override fun onRenderProcessGone(webView: WebView, detail: RenderProcessGoneDetail?): Boolean { pageGone(); return true }
        })
        inUse.clear()                              // the page that was reading them is gone (the process may have gone on for the capture)
        super.onCreate(savedInstanceState)         // BridgeActivity.load() routes the launch intent through onNewIntent()
        // the picture of the last screen in the list of recent apps would show the map; the user's own screenshots go on working
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false)
        if (!restored) Thread { tidyInbox() }.start()     // what an import that never finished has left behind
        restored = false
    }

    /**
     * The process that draws the page is gone: Android ended it to free memory, or the page used too much. Left unanswered,
     * Android would end this process too, and with it a capture that may have run for days.
     */
    private fun pageGone() {
        if (isFinishing || isDestroyed) return
        CellCaptureService.sink = null                  // readings go to the service's buffer until a new page asks for them
        inUse.clear(); Thread { tidyInbox() }.start()   // a file that was being read may be what ended the page
        // in the background a new page would need memory at once when there is none; the next opening builds it
        if (!lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) { finish(); return }
        val now = SystemClock.elapsedRealtime(); val again = goneAt > 0 && now - goneAt < 60_000
        goneAt = now
        if (again) askToReload() else recreate()
    }

    /** The page ends as soon as it is there, perhaps because of what it has stored: no endless loop. There is no page that could show this. */
    private fun askToReload() {
        val (title, text, reload, close) = when (Locale.getDefault().language) {
            "es" -> listOf("La aplicación no puede mostrar su página", "Se cerró dos veces en un minuto. Una captura en marcha continúa. Si pasa siempre, borra los datos de la aplicación en los ajustes de Android; eso elimina el historial.", "Reintentar", "Cerrar")
            "de" -> listOf("Die App kann ihre Seite nicht anzeigen", "Sie wurde innerhalb einer Minute zweimal beendet. Eine laufende Aufzeichnung geht weiter. Wenn das immer wieder geschieht, löschen Sie in den Android-Einstellungen die Daten der App; damit ist auch der Verlauf weg.", "Neu laden", "Schließen")
            else -> listOf("The app cannot show its page", "It ended twice within a minute. A capture that is running goes on. If this happens every time, clear the app's data in the Android settings; that deletes the history.", "Try again", "Close")
        }
        AlertDialog.Builder(this).setTitle(title).setMessage(text).setCancelable(false)
            .setPositiveButton(reload) { _, _ -> goneAt = SystemClock.elapsedRealtime(); recreate() }.setNegativeButton(close) { _, _ -> finish() }.show()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        // reopened from the list of recent apps, Android delivers the share that created the task once more
        if (!restored && intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) handleIntent(intent)
    }

    /** Share-sheet / "Open with" import of sysdiagnose archives, CellGuard exports, CSV logs, or shared text. */
    private fun handleIntent(intent: Intent) {
        var uri: Uri? = null; var text: String? = null
        try {
            when (intent.action) {
                Intent.ACTION_VIEW -> uri = intent.data
                Intent.ACTION_SEND -> {
                    uri = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
                    if (uri == null) text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()
                }
            }
        } catch (e: Exception) { return }          // a malformed extra must not crash the exported activity
        if (uri == null && text.isNullOrEmpty()) return
        val job = System.nanoTime().toString(); inUse.add(job)
        // Copy off the main thread into the app cache and hand the web layer a path: the page streams the file through
        // Capacitor's local file URL, so a 400 MB sysdiagnose is never held in memory.
        Thread {
            try {
                if (uri != null && !foreign(uri)) throw IOException("not a file of another app")
                val name = if (uri != null) queryName(uri) ?: "shared-file" else "shared-text.txt"
                // the page fetches this path through Capacitor.convertFileSrc(), which does not URL-encode it
                val safe = name.takeLast(400).replace(Regex("[^A-Za-z0-9._+-]"), "_").trimStart('.').takeLast(120).ifEmpty { "shared-file" }
                tidyInbox()
                val dest = File(File(inbox(this), job).apply { mkdirs() }, safe)
                if (uri != null) copy(uri, dest) else dest.writeText(text ?: "")
                // kept by the plugin until the page listens for it
                runOnUiThread { (bridge?.getPlugin("CellCapture")?.instance as? CellCapturePlugin)?.emitFile(safe, dest.absolutePath, dest.length()) }
            } catch (e: Exception) {
                release(File(inbox(this), job))
                runOnUiThread { Toast.makeText(this, "Could not read the shared file", Toast.LENGTH_LONG).show() }
            }
        }.start()
    }

    /** Any app may send this activity a link. Only content of other apps is imported, never a path or this app's own files. */
    private fun foreign(uri: Uri) = uri.scheme == "content" && uri.authority?.substringAfterLast('@')?.startsWith(packageName) == false

    /** Copies until the end or a limit: the sender decides how much it sends and may never stop. */
    private fun copy(uri: Uri, dest: File) {
        val input = contentResolver.openInputStream(uri) ?: throw IOException("no data")
        input.use { i -> dest.outputStream().use { o ->
            val buf = ByteArray(256 * 1024); var total = 0L
            while (true) {
                val n = i.read(buf); if (n < 0) break
                total += n; if (total > MAX_FILE || cacheDir.usableSpace < KEEP_FREE) throw IOException("too large")      // asked each time: another share may be filling it too
                o.write(buf, 0, n)
            }
        } }
    }

    private fun tidyInbox() { inbox(this).listFiles()?.forEach { if (it.name !in inUse) it.deleteRecursively() } }

    private fun queryName(uri: Uri): String? {
        contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0 && c.moveToFirst()) return c.getString(idx)
        }
        return uri.lastPathSegment
    }
}
