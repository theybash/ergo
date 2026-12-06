package dev.ergo.app

import android.app.AppOpsManager
import android.app.KeyguardManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import androidx.core.content.res.ResourcesCompat
import com.getcapacitor.JSObject
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/* The phone keeps the foreground app private. While at the office, Instagram asks at once.
   Other watched apps ask after five consecutive minutes. The daemon checks the office again. */
class FocusWatch(private val service: CommandService, private var atOffice: Boolean) {

    private val ctx: Context = service
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private val wm = ctx.getSystemService(WindowManager::class.java)
    private val keyguard = ctx.getSystemService(KeyguardManager::class.java)
    private val dp = ctx.resources.displayMetrics.density

    private var front: String? = null       // the package in front, from the usage record
    private var since = 0L                   // when a watched app came to the front
    private var asked = false                // this stay already asked the daemon
    private var visit = 0
    private var lookedTo = System.currentTimeMillis() - 60_000
    private var card: View? = null
    private var running = false

    private val screen = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            if (i.action == Intent.ACTION_SCREEN_OFF) stopLooking() else startLooking()
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!running) return
            try { look() } catch (e: Throwable) { Log.w(TAG, "a look failed", e) }
            if (running) main.postDelayed(this, STEP_MS)
        }
    }

    fun start() {
        val f = IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(Intent.ACTION_USER_PRESENT)
        }
        ContextCompat.registerReceiver(ctx, screen, f, ContextCompat.RECEIVER_NOT_EXPORTED)
        if (ctx.getSystemService(PowerManager::class.java).isInteractive) startLooking()
    }

    fun stop() {
        try { ctx.unregisterReceiver(screen) } catch (_: Exception) {}
        stopLooking()
        io.shutdownNow()
    }

    private fun startLooking() {
        if (running || keyguard.isKeyguardLocked) return
        if (!ready(ctx)) { Log.i(TAG, "not ready: on ${enabled(ctx)}, usage ${usageAccess(ctx)}, overlay ${Settings.canDrawOverlays(ctx)}"); return }
        running = true
        Log.i(TAG, "watching")
        main.post(tick)
    }

    private fun stopLooking() {
        running = false
        main.removeCallbacks(tick)
        resetVisit()
    }

    fun officeChanged(inside: Boolean) {
        if (inside == atOffice) return
        atOffice = inside
        resetVisit()
        if (running && inside) {
            main.removeCallbacks(tick)
            main.post(tick)
        }
    }

    private fun resetVisit() {
        visit++
        since = 0
        asked = false
        hide()
    }

    private fun look() {
        if (!ready(ctx) || keyguard.isKeyguardLocked) { stopLooking(); return }
        val now = System.currentTimeMillis()
        val usage = ctx.getSystemService(UsageStatsManager::class.java)
        if (lookedTo > now) {
            front = null
            resetVisit()
            lookedTo = now - STEP_MS
        }
        val events = usage.queryEvents(lookedTo, now) ?: return
        val e = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(e)
            if (e.eventType == UsageEvents.Event.ACTIVITY_RESUMED && front != e.packageName) {
                front = e.packageName
                resetVisit()
            }
        }
        lookedTo = now
        if (!atOffice) return
        val watchedApp = front?.takeIf { it in apps(ctx) } ?: return
        val elapsed = SystemClock.elapsedRealtime()
        if (since == 0L) since = elapsed
        if (asked || card != null || now < snoozedUntil(ctx)) return
        if (watchedApp != INSTAGRAM && elapsed - since < WATCH_MS) return
        asked = true
        Log.i(TAG, "asking the daemon")
        val stayed = ((elapsed - since) / 60_000L).toInt()
        val askedVisit = visit
        io.execute {
            try {
                val got = JSONObject(post("/focus/ask", "{}"))
                main.post {
                    if (!running || !ready(ctx) || keyguard.isKeyguardLocked || visit != askedVisit) return@post
                    setRules(ctx, got)
                    if (got.optBoolean("nudge") && watchedApp in apps(ctx)) {
                        show(got, stayed, appLabel(ctx, watchedApp))
                    }
                }
            } catch (t: Throwable) { Log.i(TAG, "no answer from the daemon: $t") }
        }
    }

    fun show(got: JSONObject, stayed: Int, appName: String = "") {
        if (card != null || !Settings.canDrawOverlays(ctx)) return
        val serif = ResourcesCompat.getFont(ctx, R.font.instrument_serif_regular)
        val sans = ResourcesCompat.getFont(ctx, R.font.inter_medium)
        fun px(v: Float) = (v * dp).toInt()
        val reason = got.optString("why")
        val time = timeOnApp(stayed, appName)
        val heading = if (reason.isBlank() && time.isNotBlank()) time
            else got.optString("line").ifBlank { "the owner," }
        val agentId = got.optString("agent_id")
        val name = got.optString("agent_name")
        val action = if (name.isNotBlank()) "Go back to $name" else "Go back"
        val tapped = {
            hide()
            tell("tapped")
            service.act(if (agentId.isNotBlank()) "chat:$agentId" else "fleet")
        }
        val dismissed = { snooze(); hide(); tell("dismissed") }
        if (got.optString("look", look(ctx)) == "B") {
            val shade = focusShade(ctx, heading, reason, if (reason.isBlank()) "" else time,
                action, tapped, dismissed)
            showOverlay(shade, shade, full = true)
            return
        }

        val dim = FrameLayout(ctx).apply { setBackgroundColor(Color.parseColor("#8C0A0A09")) }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(22f), px(22f), px(22f), px(14f))
            background = GradientDrawable().apply {
                cornerRadius = px(22f).toFloat(); setColor(Color.parseColor("#1C1B19"))
                setStroke(px(1f), Color.parseColor("#2E2C29"))
            }
            isClickable = true
        }
        box.addView(TextView(ctx).apply {
            text = "∴  ERGO"; textSize = 12f; letterSpacing = 0.12f; typeface = sans; setTextColor(MINT)
        })
        box.addView(TextView(ctx).apply {
            text = heading; textSize = 32f; typeface = serif
            setTextColor(Color.parseColor("#F2EFE9")); setPadding(0, px(10f), 0, px(6f))
        })
        if (reason.isNotBlank() && time.isNotBlank()) box.addView(TextView(ctx).apply {
            text = time; textSize = 15f; typeface = sans
            setTextColor(Color.parseColor("#A9A49B"))
        })
        box.addView(View(ctx).apply { setBackgroundColor(Color.parseColor("#2E2C29")) },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(1f)).apply { topMargin = px(14f) })
        if (reason.isNotBlank()) box.addView(TextView(ctx).apply {
            val first = got.optString("reply_preview")
            text = if (first.isBlank()) reason else "${reason.removeSuffix(".")} · “$first”"
            textSize = 14f; typeface = sans; setTextColor(Color.parseColor("#D8D3CA"))
            setPadding(0, px(12f), 0, px(12f))
        })
        box.addView(TextView(ctx).apply {
            text = action
            textSize = 16f; typeface = sans; gravity = Gravity.CENTER; setTextColor(Color.parseColor("#0D1F19"))
            background = GradientDrawable().apply { cornerRadius = px(14f).toFloat(); setColor(MINT) }
            setOnClickListener {
                tapped()
            }
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(52f)).apply { topMargin = px(6f) })
        box.addView(TextView(ctx).apply {
            text = "Not now, 15 minutes"; textSize = 15f; typeface = sans; gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#8F8A81"))
            setOnClickListener { dismissed() }
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(44f)).apply { topMargin = px(4f) })
        dim.addView(box, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM).apply { setMargins(px(10f), 0, px(10f), px(22f)) })
        // A tap on the dimmed app is the same as Not now: a nudge never traps him.
        dim.setOnClickListener { dismissed() }

        box.translationY = px(320f).toFloat()
        showOverlay(dim, box)
    }

    private fun showOverlay(root: View, animated: View, full: Boolean = false) {
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        )
        if (full) {
            coverSystemBars(root, lp)
            animated.alpha = 0f
        }
        try { wm.addView(root, lp) } catch (e: Exception) { Log.w(TAG, "no card", e); return }
        card = root
        if (full && Build.VERSION.SDK_INT >= 30) {
            root.post {
                root.windowInsetsController?.setSystemBarsAppearance(0,
                    WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                        WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS)
            }
        }
        animated.animate().translationY(0f).alpha(1f).setDuration(260).start()
        tell("shown")
    }


    @Suppress("DEPRECATION")
    private fun coverSystemBars(root: View, params: WindowManager.LayoutParams) {
        params.flags = params.flags or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS
        root.systemUiVisibility = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
            View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        if (Build.VERSION.SDK_INT >= 30) {
            params.fitInsetsTypes = 0
            params.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
        } else if (Build.VERSION.SDK_INT >= 28) {
            params.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        val left = root.paddingLeft
        val top = root.paddingTop
        val right = root.paddingRight
        val bottom = root.paddingBottom
        root.setOnApplyWindowInsetsListener { view, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val bars = insets.getInsetsIgnoringVisibility(
                    WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(left + bars.left, top + bars.top, right + bars.right, bottom + bars.bottom)
            } else {
                view.setPadding(left + insets.stableInsetLeft, top + insets.stableInsetTop,
                    right + insets.stableInsetRight, bottom + insets.stableInsetBottom)
            }
            insets
        }
    }

    private fun hide() {
        card?.let { try { wm.removeView(it) } catch (_: Exception) {} }
        card = null
    }

    private fun snooze() {
        prefs(ctx).edit().putLong("snoozed_until", System.currentTimeMillis() + SNOOZE_MS).apply()
    }

    private fun tell(what: String) = io.execute {
        try { post("/focus/event", JSONObject().put("what", what).toString()) } catch (_: Throwable) {}
    }

    private fun post(path: String, body: String): String {
        val conn = URL(Daemon.phone + path).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 3000; conn.readTimeout = 8000
            conn.requestMethod = "POST"; conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(body.toByteArray()) }
            if (conn.responseCode !in 200..299) error("answered ${conn.responseCode}")
            return conn.inputStream.use { it.readBytes() }.decodeToString()
        } finally { conn.disconnect() }
    }

    companion object {
        private const val TAG = "CCFocus"
        private const val STEP_MS = 5_000L
        private const val SNOOZE_MS = 15 * 60_000L
        private val MINT = Color.parseColor("#5AD4A8")
        private const val INSTAGRAM = "com.instagram.android"
        private const val WATCH_MS = 5 * 60_000L
        private val APPS = setOf(INSTAGRAM, "com.google.android.youtube", "com.twitter.android",
            "com.reddit.frontpage", "com.facebook.katana", "com.snapchat.android")

        private fun prefs(c: Context) = c.getSharedPreferences("focus", Context.MODE_PRIVATE)
        fun enabled(c: Context) = prefs(c).getBoolean("on", false)
        fun setEnabled(c: Context, on: Boolean) = prefs(c).edit().putBoolean("on", on).apply()
        private fun snoozedUntil(c: Context) = prefs(c).getLong("snoozed_until", 0)
        private fun apps(c: Context): Set<String> = prefs(c).getStringSet("apps", APPS) ?: APPS

        private fun look(c: Context) = prefs(c).getString("look", "A") ?: "A"

        fun appLabel(c: Context, pkg: String): String = when (pkg) {
            INSTAGRAM -> "Instagram"
            "com.google.android.youtube" -> "YouTube"
            "com.twitter.android" -> "X"
            "com.reddit.frontpage" -> "Reddit"
            "com.facebook.katana" -> "Facebook"
            "com.snapchat.android" -> "Snapchat"
            else -> try {
                c.packageManager.getApplicationLabel(c.packageManager.getApplicationInfo(pkg, 0)).toString()
            } catch (_: Exception) { pkg }
        }

        /* Rules come from a settings save, the app coming into view, or an answer to a nudge. */
        fun setRules(c: Context, got: JSONObject): Boolean {
            val list: JSONArray = got.optJSONArray("apps") ?: return false
            val watched = (0 until list.length()).mapNotNull { list.optString(it).ifBlank { null } }.toSet()
            val picked = got.optString("look", look(c)).takeIf { it == "A" || it == "B" } ?: "A"
            if (watched == apps(c) && picked == look(c)) return false
            prefs(c).edit().putStringSet("apps", watched).putString("look", picked).apply()
            return true
        }

        fun usageAccess(c: Context): Boolean {
            val ops = c.getSystemService(AppOpsManager::class.java)
            val mode = if (Build.VERSION.SDK_INT >= 29) ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), c.packageName)
                else @Suppress("DEPRECATION") ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), c.packageName)
            return mode == AppOpsManager.MODE_ALLOWED
        }

        fun ready(c: Context) = enabled(c) && usageAccess(c) && Settings.canDrawOverlays(c)

        fun status(c: Context): JSObject = JSObject().put("on", enabled(c)).put("usage", usageAccess(c))
            .put("overlay", Settings.canDrawOverlays(c))
    }
}
