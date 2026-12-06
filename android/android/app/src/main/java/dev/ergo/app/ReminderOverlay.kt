package dev.ergo.app

import android.app.KeyguardManager
import android.app.NotificationManager
import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.res.ResourcesCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/* A reminder over the app he is using, with a box to answer the agent that sent it.

   a reminder that opened Ergo's own screen restarted Minecraft. A screen of
   our own sends the game to the background, and Android may kill a heavy game there. A window
   drawn over the game leaves it in front and running, so while the phone is in use the reminder
   is this window. On a locked or dark phone the reminder screen (NoticeScreen) opens instead, with
   the same card. "There should be a message box no?": both have one. */
object ReminderOverlay {
    private var shown: View? = null
    private var shownId = ""
    private val main = Handler(Looper.getMainLooper())

    /* True when the phone is awake and unlocked, and Ergo may draw over other apps. */
    fun fits(ctx: Context): Boolean {
        val awake = ctx.getSystemService(PowerManager::class.java)?.isInteractive == true
        val locked = ctx.getSystemService(KeyguardManager::class.java)?.isKeyguardLocked != false
        return awake && !locked && Settings.canDrawOverlays(ctx)
    }

    fun show(ctx: Context, agent: String, name: String, text: String, id: String) {
        val app = ctx.applicationContext
        main.post { draw(app, agent, name, text, id) }
    }

    private fun draw(ctx: Context, agent: String, name: String, text: String, id: String) {
        val wm = ctx.getSystemService(WindowManager::class.java) ?: return
        // A newer reminder takes the place of the one on screen.
        shown?.let { try { wm.removeView(it) } catch (_: Exception) {} }
        shown = null
        // Not focusable at first: the game keeps its focus and keeps running under the window.
        // A tap on the box makes the window focusable, so the keyboard can open.
        // A card at the top, not the whole screen: the app under it stays visible, and a touch
        // outside the card goes to the app.
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT,
        ).apply { gravity = Gravity.TOP }
        lateinit var root: View
        val top = ctx.resources.getIdentifier("status_bar_height", "dimen", "android")
            .let { if (it > 0) ctx.resources.getDimensionPixelSize(it) else 0 }
        root = card(ctx, agent, name, text, id, compact = true, topInset = top,
            close = {
                try { wm.removeView(root) } catch (_: Exception) {}
                if (shown === root) { shown = null; shownId = "" }
            },
            wantKeys = {
                if (lp.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE != 0) {
                    lp.flags = lp.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE.inv()
                    try { wm.updateViewLayout(root, lp) } catch (_: Exception) {}
                }
            })
        try { wm.addView(root, lp) } catch (_: Exception) { return }
        shown = root
        shownId = id
    }

    /* The reminder card: who, what, a box to answer the agent, and OK. `close` takes the card
       away; the reminder itself is dismissed here. */
    fun card(ctx: Context, agent: String, name: String, text: String, id: String,
             close: () -> Unit, wantKeys: () -> Unit, compact: Boolean = false, topInset: Int = 0): View {
        val who = name.ifBlank { agent }
        val dp = ctx.resources.displayMetrics.density
        fun px(v: Float) = (v * dp).toInt()
        val bg = Color.parseColor("#0F0E0D")
        val mint = Color.parseColor("#66DBAF")
        val serif = ResourcesCompat.getFont(ctx, R.font.instrument_serif_regular)
        val sans = ResourcesCompat.getFont(ctx, R.font.inter_medium)
        val align = if (compact) Gravity.START else Gravity.CENTER
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            gravity = if (compact) Gravity.START else Gravity.CENTER_HORIZONTAL
            isClickable = true
            if (compact) {
                // Dark stone glass: near solid, so it reads over any game, with a hairline edge.
                background = GradientDrawable().apply {
                    cornerRadius = px(26f).toFloat(); setColor(Color.parseColor("#F01A1817"))
                    setStroke(px(1f), Color.parseColor("#1FFFFFFF"))
                }
                setPadding(px(18f), px(16f), px(16f), px(14f))
            } else {
                setBackgroundColor(bg)
                setPadding(px(28f), px(96f), px(28f), px(28f))
            }
        }
        fun dismiss() {
            if (id.isNotBlank()) {
                ctx.getSystemService(NotificationManager::class.java).cancel("brief:$id", Notices.NOTE)
                ReminderNotes.record(ctx, id, "dismissed")
            }
            close()
        }
        root.addView(TextView(ctx).apply {
            this.text = "REMINDER"; textSize = if (compact) 11f else 12f; setTextColor(Color.parseColor("#8F8A81")); typeface = sans
            gravity = align; letterSpacing = 0.16f
        })
        root.addView(TextView(ctx).apply {
            this.text = who.ifBlank { "Reminder" }; textSize = if (compact) 26f else 40f
            setTextColor(Color.parseColor("#EBE6DF")); typeface = serif
            gravity = align; setPadding(0, px(if (compact) 4f else 12f), 0, 0)
        })
        root.addView(TextView(ctx).apply {
            this.text = text; textSize = if (compact) 15f else 18f; setTextColor(Color.parseColor("#D6D0C8")); typeface = sans
            gravity = align; setLineSpacing(0f, 1.3f); setPadding(0, px(if (compact) 4f else 24f), 0, 0)
        })
        val status = TextView(ctx).apply {
            textSize = 13f; setTextColor(Color.parseColor("#8F8A81")); typeface = sans; gravity = Gravity.CENTER
            visibility = View.GONE
        }
        val box = EditText(ctx).apply {
            hint = if (who.isBlank()) "Answer" else "Answer $who"
            setHintTextColor(Color.parseColor("#6F6964")); setTextColor(Color.parseColor("#EBE6DF"))
            textSize = if (compact) 15f else 16f; typeface = sans
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            imeOptions = EditorInfo.IME_ACTION_SEND
            maxLines = 4
            if (compact) setPadding(px(16f), px(11f), px(16f), px(11f)) else setPadding(px(18f), px(14f), px(18f), px(14f))
            background = GradientDrawable().apply {
                cornerRadius = px(22f).toFloat(); setColor(Color.parseColor(if (compact) "#26FFFFFF" else "#1C1B19"))
                setStroke(px(1f), Color.parseColor("#2E2C29"))
            }
            setOnFocusChangeListener { v, has ->
                if (has) v.post { ctx.getSystemService(InputMethodManager::class.java)?.showSoftInput(v, 0) }
            }
            setOnTouchListener { _, _ -> wantKeys(); false }
        }
        val send = TextView(ctx).apply {
            this.text = "Send"; textSize = 17f; setTextColor(bg); typeface = sans; gravity = Gravity.CENTER
            background = GradientDrawable().apply { cornerRadius = px(32f).toFloat(); setColor(mint) }
            visibility = View.GONE
        }
        val ok = TextView(ctx).apply {
            this.text = "OK"; textSize = 17f; setTextColor(bg); typeface = sans; gravity = Gravity.CENTER
            background = GradientDrawable().apply { cornerRadius = px(32f).toFloat(); setColor(mint) }
            setOnClickListener { dismiss() }
        }
        // The one button says Send when there are words to send, and OK when there are none.
        box.addTextChangedListener(object : android.text.TextWatcher {
            override fun afterTextChanged(s: android.text.Editable?) {
                val words = !s.isNullOrBlank()
                send.visibility = if (words) View.VISIBLE else View.GONE
                ok.visibility = if (words) View.GONE else View.VISIBLE
            }
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
        })
        fun sendNow() {
            val words = box.text.toString().trim()
            if (words.isEmpty() || !send.isEnabled) return
            send.isEnabled = false
            status.visibility = View.VISIBLE
            status.text = "Sending"
            val o = JSONObject().put("text", "About your reminder \"$text\":\n$words").put("picked", true)
            if (agent.isNotBlank()) o.put("agent", agent)
            Thread {
                val error = try { post("/api/assist/send", o); null } catch (e: Throwable) { e.message ?: "That did not send" }
                main.post {
                    if (error == null) {
                        ctx.getSystemService(InputMethodManager::class.java)?.hideSoftInputFromWindow(box.windowToken, 0)
                        dismiss()
                    } else {
                        send.isEnabled = true
                        status.text = error
                    }
                }
            }.start()
        }
        send.setOnClickListener { sendNow() }
        box.setOnEditorActionListener { _, action, _ ->
            if (action == EditorInfo.IME_ACTION_SEND) { sendNow(); true } else false
        }
        if (compact) {
            // One row: the box, then OK or Send beside it.
            val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            row.addView(box, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            for (b in listOf(send, ok)) {
                b.textSize = 15f
                b.setPadding(px(20f), 0, px(20f), 0)
                row.addView(b, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, px(44f)).apply { marginStart = px(8f) })
            }
            root.addView(row, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = px(14f) })
            root.addView(status, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = px(6f) })
            status.gravity = Gravity.START
            // The card floats below the status bar, with a margin on each side.
            return android.widget.FrameLayout(ctx).apply {
                setPadding(px(10f), topInset + px(6f), px(10f), px(6f))
                addView(root)
            }
        }
        // The box sits right under the reminder, high on the screen, so the keyboard never
        // covers what he types.
        root.addView(box, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = px(28f) })
        root.addView(status, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = px(8f) })
        root.addView(View(ctx), LinearLayout.LayoutParams(1, 0, 1f))
        root.addView(send, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(64f)))
        root.addView(ok, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(64f)))
        // With the keyboard open, the button rides on top of it instead of hiding under it.
        val base = root.paddingBottom
        root.setOnApplyWindowInsetsListener { v, insets ->
            val under = if (android.os.Build.VERSION.SDK_INT >= 30)
                insets.getInsets(android.view.WindowInsets.Type.ime() or android.view.WindowInsets.Type.navigationBars()).bottom
            else @Suppress("DEPRECATION") insets.systemWindowInsetBottom
            v.setPadding(v.paddingLeft, v.paddingTop, v.paddingRight, base + under)
            insets
        }
        return root
    }

    private fun post(path: String, body: JSONObject): JSONObject {
        val conn = URL(Daemon.base + path).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 5000
            conn.readTimeout = 20_000
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
            val code = conn.responseCode
            val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.use { it.readBytes() }?.decodeToString().orEmpty()
            val o = try { JSONObject(text) } catch (_: Throwable) { JSONObject() }
            if (code !in 200..299) throw RuntimeException(o.optString("error").ifBlank { "The laptop said no ($code)" })
            return o
        } catch (e: java.io.IOException) {
            throw RuntimeException("The laptop seems to be offline")
        } finally {
            conn.disconnect()
        }
    }

    /* The reminder on screen was closed somewhere else, such as from another device. */
    fun keepOnly(waiting: Set<String>) {
        if (shownId.isBlank() || shownId in waiting) return
        main.post {
            val v = shown ?: return@post
            try { v.context.getSystemService(WindowManager::class.java)?.removeView(v) } catch (_: Exception) {}
            shown = null; shownId = ""
        }
    }
}
