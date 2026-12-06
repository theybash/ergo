package dev.ergo.app

import android.Manifest
import android.app.DownloadManager
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.PermissionRequest
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.widget.Toast
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebViewRenderProcess
import android.webkit.WebViewRenderProcessClient
import android.provider.Settings
import android.webkit.WebView
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.graphics.Color
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.core.content.edit
import androidx.core.net.toUri
import com.getcapacitor.BridgeActivity
import com.getcapacitor.BridgeWebChromeClient
import com.getcapacitor.BridgeWebViewClient
import com.getcapacitor.WebViewListener
import org.json.JSONObject

/* The console, full screen, loaded live from the daemon at the saved laptop address (Daemon.kt), so the app never needs a rebuild when the console changes.

   Two rules keep a call alive off screen: the WebView is never paused here (no onPause, no
   pauseTimers; Capacitor's KeepRunning default leaves timers alone too), and the call runs
   inside CommandService as a microphone foreground service.

   Back goes back one level. While the console has history behind it, back is the WebView's
   goBack, which the console turns into the screen, agent, dialog or call it came from. With
   nothing behind, back does what it always did and the app leaves the screen. Capacitor alone
   does not do this: without its App plugin, back skips the WebView and closes the app. */
class ConsoleActivity : BridgeActivity() {

    private val prefs by lazy { getSharedPreferences("app", MODE_PRIVATE) }
    private val updater by lazy { Updater(this) }

    /* When the app last left the screen, on the clock that counts deep sleep too. */
    private var stoppedAt = 0L
    private var reloadDue = false
    private var wentSince = false
    private var cover: View? = null
    private var rendererKillPending = false
    private var recreatePending = false

    private val askFirst = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        offerBubble()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        registerPlugin(CCNativePlugin::class.java)
        // The console comes from the saved laptop address. With none saved yet, Capacitor shows
        // the bundled www/index.html and the address screen opens on top.
        if (Daemon.isSet) config = Daemon.capConfig(this)
        super.onCreate(savedInstanceState)
        if (!Daemon.isSet) {
            startActivity(Intent(this, SetupActivity::class.java))
            return
        }
        restrictWebView()
        Diagnosis.init(this)
        Diagnosis.record("activity_create", mapOf("web_message_listener" to if (ErgoWeb.hasMessageListener) 1 else 0))
        if (Build.VERSION.SDK_INT >= 26) {
            val major = WebView.getCurrentWebViewPackage()?.versionName?.substringBefore('.')?.toIntOrNull()
            if (major != null) Diagnosis.record("memory", mapOf("webview" to major))
        }
        // The renderer keeps its priority when the app is off screen, so Android does not
        // reclaim it in the middle of a call.
        bridge.webView.setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, false)
        watchRenderer()
        saveDownloads()
        CommandService.bubbleHidden = false
        // Once at app start: any alarm the daemon queued, and any notifications still waiting.
        Phone.checkCommands(this)
        Phone.flush(this)
        // The phone's Firebase address to the daemon, so a call can wake it.
        CallPush.register(this)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                val web = bridge.webView
                if (web.canGoBack()) {
                    web.goBack()
                    return
                }
                // Nothing behind: the system's own back, once.
                isEnabled = false
                onBackPressedDispatcher.onBackPressed()
                isEnabled = true
            }
        })
        go(intent)
        firstLaunch()
    }

    private fun restrictWebView() {
        val home = bridge.serverUrl
        val errorPage = bridge.errorUrl
        ErgoWeb.restrict(bridge.webView)
        bridge.setWebViewClient(object : BridgeWebViewClient(bridge) {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url.toString()
                if (ErgoWeb.matches(url, home) || url == errorPage) return false
                if (request.isForMainFrame) ErgoWeb.openExternal(this@ConsoleActivity, request.url)
                return request.isForMainFrame
            }

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                val url = request.url.toString()
                // Capacitor also allows its bundled origin. Only the bundled error page uses it.
                if (!ErgoWeb.matches(url, home) && ErgoWeb.matches(url, errorPage) && url != errorPage) {
                    return WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden", emptyMap(),
                        "This page is outside Ergo".byteInputStream())
                }
                return super.shouldInterceptRequest(view, request)
            }
        })
        bridge.webView.webChromeClient = object : BridgeWebChromeClient(bridge) {
            override fun onPermissionRequest(request: PermissionRequest) {
                val supported = request.resources.all {
                    it == PermissionRequest.RESOURCE_AUDIO_CAPTURE || it == PermissionRequest.RESOURCE_VIDEO_CAPTURE
                }
                if (supported && ErgoWeb.matches(request.origin.toString(), home)) super.onPermissionRequest(request)
                else request.deny()
            }

            override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) {
                if (ErgoWeb.matches(origin, home)) super.onGeolocationPermissionsShowPrompt(origin, callback)
                else callback.invoke(origin, false, false)
            }

            override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                return ErgoWeb.matches(view.url, home) && super.onShowFileChooser(view, callback, params)
            }
        }
    }

    /* A download link in the console (the Files tab, a task's file, an attachment) reaches the
       WebView as a download, and a WebView saves nothing by itself: without this the tap did
       nothing. Android's own download manager takes it instead, saves it to Downloads, and shows
       the notification that opens it. Only links from the console itself; anything else is ignored. */
    private fun saveDownloads() {
        bridge.webView.setDownloadListener { url, agent, disposition, mime, _ ->
            if (!ErgoWeb.matches(url, bridge.serverUrl)) return@setDownloadListener
            try {
                val name = URLUtil.guessFileName(url, disposition, mime)
                val ask = DownloadManager.Request(url.toUri())
                    .setTitle(name)
                    .setMimeType(mime)
                    .addRequestHeader("User-Agent", agent)
                    .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                CookieManager.getInstance().getCookie(url)?.let { ask.addRequestHeader("Cookie", it) }
                // Before Android 10 the shared Downloads folder needs a storage permission the app
                // does not ask for, so those phones keep the file in the app's own folder.
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ask.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name)
                } else {
                    ask.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, name)
                }
                getSystemService(DownloadManager::class.java).enqueue(ask)
                Toast.makeText(this, "Downloading $name", Toast.LENGTH_SHORT).show()
            } catch (e: Exception) {
                Toast.makeText(this, "Could not download: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.action == Intent.ACTION_MAIN) CommandService.bubbleHidden = false
        go(intent)
    }

    override fun onStart() {
        super.onStart()
        // Back after a long time away: start the page over (the app froze
        // after a long time closed). Android froze the app, and the connections the page held are
        // dead with nothing to say so. The page does the same itself; this also covers a page too
        // stuck to run it. Never in a call, which lives off screen.
        val away = if (stoppedAt > 0) SystemClock.elapsedRealtime() - stoppedAt else 0L
        stoppedAt = 0L
        // Decided in onResume, after onNewIntent: an Answer arrives as a new intent, and a reload
        // here would drop the call it asks for.
        Diagnosis.record("activity_start", mapOf("away_ms" to away))
        reloadDue = away > AWAY_MS
        wentSince = false
        CommandService.appVisible = true
        CommandService.refresh(this)
        updater.check()
    }

    /* Also after the overlay settings screen, which is where the bubble first becomes allowed. */
    override fun onResume() {
        super.onResume()
        Diagnosis.resumed()
        // A wheel slice or an Answer that came in with this return goes to the page, which starts
        // itself over with the call in its address (main.jsx). Only a plain return reloads here.
        if (reloadDue && !wentSince && !CommandService.callLive) {
            showReloading()
            if (!killRenderer(1)) {
                Diagnosis.record("reload_native")
                bridge.webView.reload()
            }
        }
        reloadDue = false
        CommandService.refresh(this)
        // Also after the "install unknown apps" settings screen, for an update that waits on it.
        updater.resume()
    }

    override fun onStop() {
        Diagnosis.record("activity_stop")
        stoppedAt = SystemClock.elapsedRealtime()
        CommandService.appVisible = false
        CommandService.refresh(this)
        super.onStop()
    }

    /* A dead renderer leaves a blank screen, and one that stops answering leaves taps that do
       nothing. Either way the activity starts again with a new web view. Android would otherwise
       end the whole app for a dead renderer. A stuck renderer is ended first, which brings the
       same restart, but not in a call: a call off screen may be slow and is still worth keeping. */
    // Keep the old page covered until it loads or a fresh activity takes its place.
    private fun showReloading() {
        if (cover != null) return
        Diagnosis.record("cover_show")
        val parent = bridge.webView.parent as? ViewGroup ?: return
        val view = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0F0E0D"))
            isClickable = true
        }
        parent.addView(view, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        cover = view
        view.postDelayed({ recoverCoveredPage(view) }, 10_000)
    }

    private fun recoverCoveredPage(view: View) {
        if (cover !== view || isDestroyed || isFinishing || recreatePending) return
        // An incoming call can start while recovery waits. Never end its renderer.
        if (CommandService.callLive) {
            view.postDelayed({ recoverCoveredPage(view) }, 10_000)
            return
        }
        Diagnosis.record("cover_timeout")
        if (rendererKillPending || !killRenderer(2)) restartPage()
        else view.postDelayed({ recoverCoveredPage(view) }, 10_000)
    }

    private fun killRenderer(reason: Int): Boolean {
        if (CommandService.callLive || isDestroyed || isFinishing) return false
        if (rendererKillPending || recreatePending) return true
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return false
        val renderer = bridge.webView.webViewRenderProcess ?: return false
        Diagnosis.record("renderer_kill_planned", mapOf("reason" to reason))
        rendererKillPending = true
        val killed = try { renderer.terminate() } catch (_: RuntimeException) { false }
        if (!killed) rendererKillPending = false
        return killed
    }

    private fun restartPage() {
        if (recreatePending || isDestroyed || isFinishing) return
        recreatePending = true
        Diagnosis.record("renderer_recreate")
        recreate()
    }

    private fun hideReloading() {
        val view = cover ?: return
        cover = null
        Diagnosis.record("cover_hide")
        (view.parent as? ViewGroup)?.removeView(view)
    }

    private fun watchRenderer() {
        bridge.addWebViewListener(object : WebViewListener() {
            override fun onPageLoaded(webView: WebView?) {
                Diagnosis.record("page_loaded")
                // The fresh page is in; a moment more lets it draw before the cover goes.
                val loadedCover = cover
                bridge.webView.postDelayed({
                    if (cover === loadedCover && !rendererKillPending && !recreatePending) hideReloading()
                }, 300)
            }

            override fun onRenderProcessGone(webView: WebView?, detail: RenderProcessGoneDetail?): Boolean {
                Diagnosis.record("renderer_gone", mapOf("reason" to if (detail?.didCrash() == true) 1 else 0))
                if (CommandService.callLive && !NativeCall.live) CommandService.callEnded(this@ConsoleActivity)
                restartPage()
                return true
            }
        })
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            bridge.webView.setWebViewRenderProcessClient(mainExecutor, object : WebViewRenderProcessClient() {
                override fun onRenderProcessUnresponsive(view: WebView, renderer: WebViewRenderProcess?) {
                    Diagnosis.record("renderer_stall")
                    if (CommandService.appVisible && !CommandService.callLive) {
                        showReloading()
                        if (!killRenderer(3)) restartPage()
                    }
                }
                override fun onRenderProcessResponsive(view: WebView, renderer: WebViewRenderProcess?) { Diagnosis.record("renderer_ready") }
            })
        }
    }

    override fun onDestroy() {
        Diagnosis.record("activity_destroy")
        // Closing the console ends its web call. A native call has a separate activity.
        if (isFinishing && CommandService.callLive && !NativeCall.live) CommandService.callEnded(this)
        super.onDestroy()
    }

    /* A wheel slice sent the app here. A console that is up handles it in place, without a
       reload; one that is not up yet loads the same thing as a deep link. */
    private fun go(intent: Intent) {
        intent.getStringExtra(ReminderNotes.EXTRA_ID)?.takeIf { it.isNotBlank() }?.let {
            ReminderNotes.record(this, it, "dismissed")
            intent.removeExtra(ReminderNotes.EXTRA_ID)
        }
        val what = intent.getStringExtra(EXTRA_GO) ?: return
        intent.removeExtra(EXTRA_GO)
        // Prompt on the front desk's call screen: the call's sentence, quoted in the chat it opens.
        val pin = intent.getStringExtra(EXTRA_PIN).orEmpty()
        intent.removeExtra(EXTRA_PIN)
        wentSince = true
        if (what == "return-call") {
            if (CommandService.callLive && !NativeCall.live) {
                CCNativePlugin.send(JSONObject().put("do", "return-call"))
            }
            return
        }
        if (what.startsWith("widget/")) {
            val parts = what.split('/')
            val tab = parts.getOrNull(1)?.takeIf { it == "todo" || it == "offers" } ?: return
            val id = parts.getOrNull(2).orEmpty()
            if (id.isNotEmpty() && !id.matches(Regex("[0-9a-f]{10}"))) return
            val hash = "#/widget/$tab/$id"
            CCNativePlugin.send(JSONObject().put("do", "screen").put("screen", "insights").put("hash", hash)) { heard ->
                if (!heard && !isFinishing && !isDestroyed && !CommandService.callLive)
                    bridge.webView.loadUrl(bridge.serverUrl.trimEnd('/') + "/?screen=insights" + hash)
            }
            return
        }
        val (message, path) = when (what) {
            "voice" -> JSONObject().put("do", "voice") to "/?voice=call"
            "keys" ->
                if (CommandService.callLive) JSONObject().put("do", "keys") to "/?voice=keys"
                else JSONObject().put("do", "voice").put("keys", true) to "/?voice=keys"
            "pa" -> JSONObject().put("do", "screen").put("screen", "chat").put("hash", "#/a/personal-assistant") to
                "/?screen=chat#/a/personal-assistant"
            "fleet" -> JSONObject().put("do", "screen").put("screen", "fleet") to "/?screen=fleet"
            else -> {
                // A bar on the wheel: that agent's chat, where its ask card waits.
                val agent = what.removePrefix("chat:").takeIf { what.startsWith("chat:") && it.isNotBlank() }
                    ?: return
                val hash = "#/a/" + android.net.Uri.encode(agent)
                if (pin.isNotBlank()) {
                    JSONObject().put("do", "screen").put("screen", "chat").put("hash", hash).put("pin", pin) to
                        "/?screen=chat&pin=" + android.net.Uri.encode(pin) + hash
                } else {
                    JSONObject().put("do", "screen").put("screen", "chat").put("hash", hash) to "/?screen=chat$hash"
                }
            }
        }
        CCNativePlugin.send(message) { heard ->
            if (!heard && !isFinishing && !isDestroyed && !recreatePending && !CommandService.callLive) {
                bridge.webView.loadUrl(bridge.serverUrl.trimEnd('/') + path)
            }
        }
    }

    /* The microphone and notifications are asked for once, at the first launch. */
    private fun firstLaunch() {
        if (prefs.getBoolean("asked", false)) {
            offerBubble()
            return
        }
        prefs.edit { putBoolean("asked", true) }
        val want = mutableListOf(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33) want.add(Manifest.permission.POST_NOTIFICATIONS)
        askFirst.launch(want.toTypedArray())
    }

    /* The bubble needs "display over other apps", which only the settings screen can grant. */
    private fun offerBubble() {
        if (!CommandService.BUBBLE || Settings.canDrawOverlays(this) || prefs.getBoolean("noBubble", false)) return
        AlertDialog.Builder(this)
            .setTitle("Show the bubble?")
            .setMessage("A small bubble over other apps lets you call the front desk or open a chat from anywhere.")
            .setPositiveButton("Open settings") { _, _ ->
                startActivity(
                    Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, "package:$packageName".toUri())
                )
            }
            .setNegativeButton("Not now", null)
            .setNeutralButton("Never") { _, _ -> prefs.edit { putBoolean("noBubble", true) } }
            .show()
    }

    companion object {
        const val EXTRA_GO = "go"
        const val EXTRA_PIN = "pin"
        const val AWAY_MS = 10 * 60 * 1000L
    }
}
