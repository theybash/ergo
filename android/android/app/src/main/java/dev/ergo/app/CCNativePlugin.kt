package dev.ergo.app

import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.net.Uri
import android.provider.Settings
import org.json.JSONArray
import org.json.JSONObject
import java.lang.ref.WeakReference

/* The one bridge between the console and the app. The page calls in when a voice call starts,
   ends or changes; the app talks back with a `ccnative` window event (see web-react
   src/shell/native.js). */
@CapacitorPlugin(name = "CCNative")
class CCNativePlugin : Plugin() {

    /* The local pages' buttons: ergo://setup opens the address screen ("Change address"),
       ergo://retry loads the console again from the saved address ("Try again"). */
    override fun shouldOverrideLoad(url: android.net.Uri): Boolean? {
        if (url.scheme != "ergo") return null
        when (url.host) {
            "setup" -> context.startActivity(android.content.Intent(context, SetupActivity::class.java))
            "retry" -> if (Daemon.isSet) bridge.webView.post { bridge.webView.loadUrl(Daemon.base + "/") }
        }
        return true
    }

    override fun load() {
        current = WeakReference(this)
    }

    override fun handleOnDestroy() {
        if (current.get() === this) current = WeakReference(null)
        super.handleOnDestroy()
    }

    @PluginMethod
    fun widgetsChanged(call: PluginCall) {
        WidgetData.refresh(context)
        call.resolve()
    }

    @PluginMethod
    fun focusStatus(call: PluginCall) { call.resolve(FocusWatch.status(context)) }

    @PluginMethod
    fun focusStart(call: PluginCall) {
        FocusWatch.setEnabled(context, true)
        activity.runOnUiThread {
            when {
                !FocusWatch.usageAccess(context) -> activity.startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
                !Settings.canDrawOverlays(context) -> activity.startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + context.packageName)))
            }
            CommandService.focusChanged()
            call.resolve(FocusWatch.status(context))
        }
    }

    @PluginMethod
    fun focusStop(call: PluginCall) {
        FocusWatch.setEnabled(context, false)
        CommandService.focusChanged()
        call.resolve(FocusWatch.status(context))
    }

    @PluginMethod
    fun focusRules(call: PluginCall) {
        if (FocusWatch.setRules(context, call.data)) CommandService.focusChanged()
        call.resolve()
    }

    @PluginMethod
    fun focusApps(call: PluginCall) {
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val pm = context.packageManager
        @Suppress("DEPRECATION")
        val apps = pm.queryIntentActivities(launcher, 0)
            .filter { it.activityInfo.packageName != context.packageName }
            .distinctBy { it.activityInfo.packageName }
        val found = JSONArray()
        for (app in apps) {
            found.put(JSObject().put("package", app.activityInfo.packageName)
                .put("label", app.loadLabel(pm).toString()))
        }
        call.resolve(JSObject().put("apps", found))
    }

    override fun handleOnResume() {
        super.handleOnResume()
        // Back from the usage access or overlay screen: start watching if both are given now.
        CommandService.focusChanged()
    }

    /* A page event for phone diagnosis: a fixed name and numbers only (docs/diagnosis.md). The
       reply carries the native clock, so the page can pair its own clock with it. */
    @PluginMethod
    fun diagnosis(call: PluginCall) {
        Diagnosis.init(context)
        Diagnosis.page(call.data)
        call.resolve(JSObject().put("elapsed_ms", android.os.SystemClock.elapsedRealtime()))
    }

    @PluginMethod
    fun diagnosisCapture(call: PluginCall) {
        Diagnosis.init(context)
        Diagnosis.upload(explicit = true)
        call.resolve(JSObject().put("ok", true))
    }

    /* Float this agent's face over every app: "Float" in the chat menu. */
    @PluginMethod
    fun float(call: PluginCall) {
        val id = call.getString("agent") ?: ""
        if (!android.provider.Settings.canDrawOverlays(context)) {
            call.resolve(JSObject().put("ok", false).put("why", "overlay"))
            return
        }
        CommandService.float(context, id, call.getString("name"))
        call.resolve(JSObject().put("ok", id.isNotBlank()))
    }

    /* The chime when an agent finishes its turn, for Config. */
    /* The feed's video in full screen ("full screen, naturally goes in
       the horizontal mode"). The web view refuses the page's own full screen, so the page covers
       itself and asks here: the bars hide, and a wide video turns the phone sideways. Off puts
       both back. */
    @PluginMethod
    fun videoMode(call: PluginCall) {
        val on = call.getBoolean("on") ?: false
        val landscape = call.getBoolean("landscape") ?: false
        val act = activity ?: run { call.resolve(); return }
        act.runOnUiThread {
            val bars = androidx.core.view.WindowCompat.getInsetsController(act.window, act.window.decorView)
            if (on) {
                bars.systemBarsBehavior = androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                bars.hide(androidx.core.view.WindowInsetsCompat.Type.systemBars())
                if (landscape) act.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            } else {
                bars.show(androidx.core.view.WindowInsetsCompat.Type.systemBars())
                act.requestedOrientation = android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
            }
            call.resolve()
        }
    }

    @PluginMethod
    fun getChime(call: PluginCall) {
        call.resolve(JSObject().put("chime", Notices.chime(context)))
    }

    @PluginMethod
    fun setChime(call: PluginCall) {
        Notices.setChime(context, call.getString("chime") ?: "")
        call.resolve(JSObject().put("chime", Notices.chime(context)))
    }

    /* Who is on the line, for the call notification: the agent that rang, or the front desk. */
    @PluginMethod
    fun callName(call: PluginCall) {
        CommandService.callName(call.getString("name") ?: "")
        call.resolve()
    }

    @PluginMethod
    fun callStarted(call: PluginCall) {
        CommandService.callStarted(context)
        call.resolve()
    }

    @PluginMethod
    fun callEnded(call: PluginCall) {
        CommandService.callEnded(context)
        call.resolve()
    }

    /* The NativeCall spike's switch: {on} turns an agent's ring into a native call on Answer.
       Answers whether it is on. Without {on}, only answers. */
    @PluginMethod
    fun nativeCall(call: PluginCall) {
        if (call.data.has("on")) NativeCall.setEnabled(context, call.getBoolean("on", false) == true)
        call.resolve(JSObject().put("on", NativeCall.enabled(context)))
    }

    /* The call on the loudspeaker or the earpiece. Answers which one it is now. */
    @PluginMethod
    fun setSpeaker(call: PluginCall) {
        val speak = call.getBoolean("on", false) == true
        main.post {
            CallAudio.setSpeaker(context, speak)
            call.resolve(JSObject().put("on", CallAudio.speaker))
        }
    }

    @PluginMethod
    fun speakerInfo(call: PluginCall) {
        call.resolve(com.getcapacitor.JSObject().put("info", CallAudio.info(context).toString()))
    }

    @PluginMethod
    fun getSpeaker(call: PluginCall) {
        call.resolve(com.getcapacitor.JSObject().put("on", CallAudio.speaker))
    }

    @PluginMethod
    fun callState(call: PluginCall) {
        CommandService.callState(call.getBoolean("muted", false) == true, call.getBoolean("paused", false) == true)
        call.resolve()
    }

    /* The wheel's theme, from the Config page: "hud", "glass", "bubbles", "dial" or "glass2". */
    @PluginMethod
    fun setWheelTheme(call: PluginCall) {
        val theme = CommandService.setWheelTheme(context, call.getString("theme") ?: CommandService.THEME_HUD)
        call.resolve(JSObject().put("theme", theme))
    }

    @PluginMethod
    fun getWheelTheme(call: PluginCall) {
        call.resolve(JSObject().put("theme", CommandService.wheelTheme(context)))
    }

    /* Blur behind the menu themes, from the Config page: on or off. */
    @PluginMethod
    fun setDialBlur(call: PluginCall) {
        val on = CommandService.setDialBlur(context, call.getBoolean("on", false) == true)
        call.resolve(JSObject().put("on", on))
    }

    @PluginMethod
    fun getDialBlur(call: PluginCall) {
        call.resolve(JSObject().put("on", CommandService.dialBlur(context)))
    }

    /* The menu themes' words, from the Config page: "one" at a time, or "none". */
    @PluginMethod
    fun setMenuWords(call: PluginCall) {
        val w = CommandService.setMenuWords(context, call.getString("words") ?: CommandService.WORDS_ONE)
        call.resolve(JSObject().put("words", w))
    }

    @PluginMethod
    fun getMenuWords(call: PluginCall) {
        call.resolve(JSObject().put("words", CommandService.menuWordsName(context)))
    }

    /* Whether Recent follows the console's view, from the Config page. */
    @PluginMethod
    fun setRecentFollowsView(call: PluginCall) {
        val on = CommandService.setRecentFollowsView(context, call.getBoolean("on", false) == true)
        call.resolve(JSObject().put("on", on))
    }

    @PluginMethod
    fun getRecentFollowsView(call: PluginCall) {
        call.resolve(JSObject().put("on", CommandService.recentFollowsView(context)))
    }

    /* Whether Needs you follows the console's view, from the Config page. */
    @PluginMethod
    fun setNeedsFollowsView(call: PluginCall) {
        val on = CommandService.setNeedsFollowsView(context, call.getBoolean("on", false) == true)
        call.resolve(JSObject().put("on", on))
    }

    @PluginMethod
    fun getNeedsFollowsView(call: PluginCall) {
        call.resolve(JSObject().put("on", CommandService.needsFollowsView(context)))
    }

    /* The console's current view, told on start and at every change. */
    @PluginMethod
    fun setMenuView(call: PluginCall) {
        val v = CommandService.setMenuView(context, call.getString("view") ?: "all")
        call.resolve(JSObject().put("view", v))
    }

    /* What a full the front desk call screen needs, for the Config page, and a way to each switch. */
    @PluginMethod
    fun getCallSetup(call: PluginCall) {
        call.resolve(JSObject.fromJSONObject(DeskCall.setup(context)))
    }

    @PluginMethod
    fun setTelecom(call: PluginCall) {
        DeskTelecom.setEnabled(context, call.getBoolean("on", true) == true)
        call.resolve(JSObject().put("on", DeskTelecom.enabled(context)))
    }

    @PluginMethod
    fun openCallSetting(call: PluginCall) {
        DeskCall.openSetting(context, call.getString("which") ?: "")
        call.resolve()
    }

    /* Whether Ergo may read notifications, for the Config page's Read notifications row. */
    @PluginMethod
    fun getNotificationAccess(call: PluginCall) {
        call.resolve(JSObject().put("on", NoticeListener.enabled(context)).put("pending", Phone.pending(context)))
    }

    /* Opens the system's notification access settings, on Ergo's own page where Android allows. */
    @PluginMethod
    fun openNotificationAccess(call: PluginCall) {
        try {
            val detail = if (android.os.Build.VERSION.SDK_INT >= 30) {
                android.content.Intent(android.provider.Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                    .putExtra(
                        android.provider.Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                        android.content.ComponentName(context, NoticeListener::class.java).flattenToString(),
                    )
            } else null
            val list = android.content.Intent(android.provider.Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
            val go = (detail ?: list).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)
            try {
                context.startActivity(go)
            } catch (_: Throwable) {
                context.startActivity(list.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
            }
            call.resolve(JSObject().put("ok", true))
        } catch (e: Throwable) {
            call.resolve(JSObject().put("ok", false))
        }
    }

    companion object {
        private val main = Handler(Looper.getMainLooper())
        private var current = WeakReference<CCNativePlugin>(null)

        /* One message to the page. `done` hears false when no console is loaded to take it,
           so the caller can load a deep link instead. */
        fun send(message: JSONObject, done: ((Boolean) -> Unit)? = null) {
            main.post {
                val plugin = current.get()
                val host = plugin?.activity
                val web = plugin?.bridge?.webView
                if (host == null || host.isFinishing || host.isDestroyed || web?.isAttachedToWindow != true) {
                    done?.invoke(false)
                    return@post
                }
                val origin = ErgoWeb.origin(plugin.bridge.serverUrl)
                if (origin == null) {
                    done?.invoke(false)
                    return@post
                }
                val js = "(function(){if(location.origin!==${JSONObject.quote(origin)}||!window.ccNativeReady){return false}" +
                    "window.dispatchEvent(new CustomEvent('ccnative',{detail:$message}));return true})()"
                try {
                    web.evaluateJavascript(js) { result -> done?.invoke(result == "true") }
                } catch (_: IllegalStateException) {
                    done?.invoke(false)
                }
            }
        }
    }
}
