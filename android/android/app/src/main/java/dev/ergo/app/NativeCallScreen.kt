package dev.ergo.app

import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.Gravity
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView

/* The native call screen, for the NativeCall spike: who is on the line, the time, Mute, Speaker,
   Prompt and Hang up. Black, quiet, no pills; mint only for Mute or Speaker while it is on.
   Prompt opens the agent's chat and the call goes on ("There's no
   speaker and prompt button"). It shows over the lock screen,
   so Answer never waits for an unlock. */
class NativeCallScreen : Activity() {

    private val ink = Color.parseColor("#EBE6DF")
    private val dim = Color.parseColor("#A8A29E")
    private val faint = Color.parseColor("#3A3735")
    private val mint = Color.parseColor("#5AD4A8")
    private val rose = Color.parseColor("#E25958")

    private val main = Handler(Looper.getMainLooper())
    private lateinit var name: TextView
    private lateinit var clock: TextView
    private lateinit var mute: ImageView
    private lateinit var loud: ImageView
    private val tick = object : Runnable {
        override fun run() { draw(); main.postDelayed(this, 1000) }
    }
    private val changed: () -> Unit = { draw() }

    private fun dp(v: Float) = (v * resources.displayMetrics.density).toInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        }
        window.statusBarColor = Color.BLACK
        window.navigationBarColor = Color.BLACK
        val serif = androidx.core.content.res.ResourcesCompat.getFont(this, R.font.instrument_serif_regular)
        val sans = androidx.core.content.res.ResourcesCompat.getFont(this, R.font.inter_medium)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setBackgroundColor(Color.BLACK)
            setPadding(0, dp(96f), 0, dp(48f))
        }
        name = TextView(this).apply {
            textSize = 52f; setTextColor(ink); typeface = serif; gravity = Gravity.CENTER
        }
        clock = TextView(this).apply {
            textSize = 15f; setTextColor(dim); typeface = sans; gravity = Gravity.CENTER
            setPadding(0, dp(8f), 0, 0)
        }
        root.addView(name)
        root.addView(clock)
        root.addView(android.view.View(this), LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))

        fun disc(icon: Int, label: String, turn: Float, act: () -> Unit) = ImageView(this).apply {
            setImageResource(icon)
            rotation = turn
            scaleType = ImageView.ScaleType.CENTER
            contentDescription = label
            setOnClickListener { act() }
        }
        fun column(v: ImageView, label: String) = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            addView(v, LinearLayout.LayoutParams(dp(76f), dp(76f)))
            addView(TextView(context).apply {
                text = label; textSize = 13f; setTextColor(dim); typeface = sans; gravity = Gravity.CENTER
                setPadding(0, dp(12f), 0, 0)
            })
        }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        fun half() = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        mute = disc(R.drawable.ic_mic, "Mute", 0f) { NativeCall.setMuted(!NativeCall.muted) }
        loud = disc(R.drawable.ic_speaker, "Speaker", 0f) { NativeCall.setSpeaker(this, !NativeCall.speaker) }
        val ask = disc(R.drawable.ic_prompt, "Prompt", 0f) { prompt() }.apply {
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.TRANSPARENT); setStroke(dp(1f), faint) }
            setColorFilter(ink)
        }
        val end = disc(R.drawable.ic_call, "Hang up", 135f) { NativeCall.hangUp(this) }.apply {
            background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(rose) }
        }
        row.addView(column(mute, "Mute"), half())
        row.addView(column(loud, "Speaker"), half())
        if (NativeCall.agent.isNotBlank()) row.addView(column(ask, "Prompt"), half())
        row.addView(column(end, "Hang up"), half())
        root.addView(row, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            setMargins(dp(8f), 0, dp(8f), 0)
        })
        setContentView(root)
        draw()
    }

    override fun onStart() {
        super.onStart()
        NativeCall.listen(changed)
        main.post(tick)
    }

    override fun onStop() {
        super.onStop()
        NativeCall.unlisten(changed)
        main.removeCallbacks(tick)
    }

    private fun draw() {
        name.text = NativeCall.who.ifBlank { "Ergo" }
        val state = NativeCall.state
        clock.text = when {
            state == NativeCall.State.LIVE && NativeCall.since > 0 -> {
                val s = (SystemClock.elapsedRealtime() - NativeCall.since) / 1000
                "%d:%02d".format(s / 60, s % 60)
            }
            state == NativeCall.State.CONNECTING || state == NativeCall.State.READY ||
                state == NativeCall.State.PREPARING -> "connecting"
            else -> NativeCall.problem.ifBlank { "call ended" }
        }
        mute.background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            if (NativeCall.muted) setColor(mint) else { setColor(Color.TRANSPARENT); setStroke(dp(1f), faint) }
        }
        mute.setColorFilter(if (NativeCall.muted) Color.BLACK else ink)
        loud.background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            if (NativeCall.speaker) setColor(mint) else { setColor(Color.TRANSPARENT); setStroke(dp(1f), faint) }
        }
        loud.setColorFilter(if (NativeCall.speaker) Color.BLACK else ink)
        // The call is over: the screen goes a moment later.
        if (state == NativeCall.State.IDLE || state == NativeCall.State.ENDED) {
            main.postDelayed({ if (!NativeCall.live) finish() }, 800)
        }
    }

    /* Prompt: the agent's chat opens over the call, which goes on. The same unlock as Prompt on
       the ring screen: every outcome opens the app. */
    private fun prompt() {
        val agent = NativeCall.agent
        if (agent.isBlank()) return
        val open = {
            startActivity(Intent(this, ConsoleActivity::class.java).putExtra(ConsoleActivity.EXTRA_GO, "chat:$agent")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        }
        val km = getSystemService(KeyguardManager::class.java)
        if (Build.VERSION.SDK_INT >= 26 && km.isKeyguardLocked) {
            var done = false
            val once = { if (!done) { done = true; open() } }
            km.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() = once()
                override fun onDismissCancelled() = once()
                override fun onDismissError() = once()
            })
        } else open()
    }
}
