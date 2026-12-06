package dev.ergo.app

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.SharedPreferences
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.*
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.util.Locale
import kotlin.math.roundToInt

class WidgetSheet : Activity(), SharedPreferences.OnSharedPreferenceChangeListener {
    private var action = ""
    private var value = ""
    private var launched = false
    private var editor: EditText? = null
    private var day = 0
    private var restored: String? = null
    private val main = Handler(Looper.getMainLooper())
    private val mint = Color.rgb(102,219,175)
    private val stone = Color.rgb(15,14,13)
    private val words = Color.rgb(236,231,224)
    private val faint = Color.rgb(168,162,158)
    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (action) {
                "record" -> finish()
                "stop" -> showStopped()
            }
        }
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        action = state?.getString("action") ?: intent.getStringExtra("rowAction") ?: intent.action.orEmpty()
        value = state?.getString("value") ?: intent.getStringExtra("value").orEmpty()
        day = state?.getInt("day") ?: 0
        restored = state?.getString("text")
        WidgetNotes.recover(this)
        ContextCompat.registerReceiver(this, receiver, IntentFilter(WidgetRecorder.CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED)
        widgetPrefs().registerOnSharedPreferenceChangeListener(this)
        window.setGravity(Gravity.BOTTOM)
        window.setLayout(-1, -2)
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        setFinishOnTouchOutside(true)
        when (action) {
            "record" -> Unit
            "stop" -> {
                val n = WidgetNotes.get(this, value)
                if (n?.stage == "recording") startService(Intent(this, WidgetRecorder::class.java).setAction("stop").putExtra("note", value))
                else showStopped()
            }
            "caption", "review" -> captionSheet()
            "undo" -> if (WidgetNotes.undo(this, value)) { action = "caption"; captionSheet() } else finish()
            "add" -> addSheet()
            "others" -> { others(); WidgetData.refresh(this) }
            "busy" -> busy()
            "todo", "offers" -> { openWidgetItem(this, action, value); finish() }
            "tick", "yes", "no" -> { WidgetData.act(this, action, value); finish() }
            "pending" -> { widgetToast("This task is waiting to sync."); finish() }
            else -> finish()
        }
    }
    override fun onPostResume() {
        super.onPostResume()
        if (action != "record" || launched) return
        launched = true
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) startRecording()
        else requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
    }
    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code == 1 && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) startRecording()
        else { widgetToast("Allow the microphone to record a note."); finish() }
    }
    private fun startRecording() {
        WidgetNotes.current(this)?.let {
            value = it.id
            if (it.stage == "recording") finish() else { action = "caption"; captionSheet() }
            return
        }
        try {
            ContextCompat.startForegroundService(this, Intent(this, WidgetRecorder::class.java).putExtra("agent", value))
            main.postDelayed({ if (!isFinishing && action == "record") finish() }, 5000)
        } catch (_: RuntimeException) { widgetToast("Android could not start the microphone."); finish() }
    }
    private fun showStopped() {
        val n = WidgetNotes.get(this, value)
        if (n == null) finish() else if (n.stage != "recording") { action = "caption"; captionSheet() }
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()
    private fun rounded(color: Int, corners: Int) = GradientDrawable().apply { setColor(color); cornerRadius = dp(corners).toFloat() }
    private fun label(title: String, size: Int = 14, font: Int = R.font.inter_medium) = TextView(this).apply {
        text = title; textSize = size.toFloat(); typeface = resources.getFont(font); setTextColor(words)
        gravity = Gravity.CENTER_VERTICAL; includeFontPadding = false
    }
    private fun root(): LinearLayout {
        val panel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val rad = dp(26).toFloat()
            background = rounded(stone, 0).apply { cornerRadii = floatArrayOf(rad,rad,rad,rad,0f,0f,0f,0f) }
            setPadding(dp(20), dp(17), dp(18), dp(15))
        }
        setContentView(panel)
        window.setLayout(-1, -2)
        return panel
    }
    private fun line(panel: LinearLayout) = LinearLayout(this).apply {
        gravity = Gravity.CENTER_VERTICAL
        panel.addView(this, -1, dp(46))
    }
    private fun spacer(row: LinearLayout) { row.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f)) }
    private fun button(row: LinearLayout, title: String, onTap: () -> Unit) {
        val target = label(title).apply {
            setTextColor(Color.rgb(6,18,14)); gravity = Gravity.CENTER; background = rounded(mint,12)
            setPadding(dp(19),0,dp(19),0); setOnClickListener { onTap() }
        }
        row.addView(target, -2, dp(36))
    }
    private fun face(row: LinearLayout, a: WidgetAgent, size: Int) {
        row.addView(ImageView(this).apply {
            setImageBitmap(WidgetArt.face(this@WidgetSheet, a))
            background = rounded(stone,5); clipToOutline = true
        }, dp(size), dp(size))
    }
    private fun input(panel: LinearLayout, hintText: String, initial: String, limit: Int, submit: () -> Unit): EditText {
        val field = EditText(this).apply {
            typeface = resources.getFont(R.font.instrument_serif_regular); textSize = 26f
            setTextColor(words); setHintTextColor(faint); background = null; hint = hintText
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            setSingleLine(true); imeOptions = EditorInfo.IME_ACTION_DONE
            filters = arrayOf(InputFilter.LengthFilter(limit))
            setPadding(0, 0, 0, 0); setText(initial); setSelection(length())
            setOnEditorActionListener { _, id, _ -> if (id == EditorInfo.IME_ACTION_DONE) { submit(); true } else false }
        }
        editor = field
        panel.addView(field, -1, dp(58))
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE or WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        field.requestFocus()
        field.post { getSystemService(InputMethodManager::class.java).showSoftInput(field, InputMethodManager.SHOW_IMPLICIT) }
        return field
    }

    private fun addSheet() {
        val panel = root()
        val submit = {
            val title = editor?.text.toString().trim()
            if (title.isNotEmpty()) {
                val body = JSONObject().put("title", title)
                if (day < 2) body.put("due", LocalDate.now().plusDays(day.toLong()).atTime(LocalTime.of(23,59,59)).atZone(ZoneId.systemDefault()).toEpochSecond())
                WidgetData.act(this, "add", body = body); finish()
            } else editor?.error = "Enter a task"
        }
        input(panel, "Add a task", restored.orEmpty(), 160, submit)
        val row = line(panel)
        val tabs = listOf("Today", "Tomorrow", "No day").map { title ->
            label(title).apply { setPadding(0,0,dp(14),0); row.addView(this, -2, -1) }
        }
        fun select(i: Int) {
            day = i
            tabs.forEachIndexed { index, tab ->
                tab.setTextColor(if (index == day) words else faint)
                val bar = if (index == day) rounded(mint, 1).apply { setBounds(0,0,dp(28),dp(2)) } else null
                tab.setCompoundDrawables(null,null,null,bar)
                tab.isSelected = index == day
            }
        }
        tabs.forEachIndexed { i,v -> v.setOnClickListener { select(i) } }
        select(day); spacer(row); button(row, "Add", submit)
    }

    private fun captionSheet() {
        val n = WidgetNotes.get(this, value) ?: return finish()
        val a = WidgetData.agent(this, n.agent)
        val panel = root()
        val send = { WidgetNotes.send(this, n.id, editor?.text?.toString().orEmpty()); finish() }
        input(panel, "Caption for " + a.name, restored ?: n.caption, 2000, send)
        if (n.error.isNotBlank()) panel.addView(label(n.error, 13).apply { setTextColor(WidgetArt.rose) })
        val row = line(panel)
        face(row, a, 24)
        row.addView(label("To " + a.name).apply { setPadding(dp(8),0,dp(9),0) })
        val seconds = n.length / 1000
        row.addView(label(String.format(Locale.ROOT, "%d:%02d", seconds / 60, seconds % 60), 12, R.font.widget_mono).apply { setTextColor(faint) })
        spacer(row)
        if (n.stage == "failed") row.addView(label("Discard",12).apply {
            setPadding(dp(6),0,dp(10),0); setOnClickListener {
                AlertDialog.Builder(this@WidgetSheet).setMessage("Discard this saved recording?")
                    .setNegativeButton("Keep", null).setPositiveButton("Discard") { _, _ ->
                        WidgetNotes.remove(this@WidgetSheet, n.id); ErgoWidget.redraw(this@WidgetSheet); finish()
                    }.show()
            }
        })
        button(row, "Send", send)
    }

    private fun others() {
        val panel = root()
        panel.addView(label("Who gets it?", 26, R.font.instrument_serif_regular), -1, dp(45))
        val agents = WidgetData.agents(this)
        val scroll = ScrollView(this)
        panel.addView(scroll, -1, minOf(agents.size * dp(48), resources.displayMetrics.heightPixels / 2))
        val list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }; scroll.addView(list)
        agents.forEach { a ->
            val row = line(list); face(row, a, 32)
            row.addView(label(a.name).apply { setPadding(dp(12),0,0,0) })
            row.setOnClickListener {
                startActivity(sheetIntent(this, "record", a.id)); finish()
            }
        }
    }
    private fun busy() {
        val panel = root()
        panel.addView(label("This agent is working", 25, R.font.instrument_serif_regular))
        val row = line(panel)
        button(row, "Steer it now") { WidgetData.act(this, "yes", value, JSONObject().put("mode", "now")); finish() }
        spacer(row)
        button(row, "Remind me") { WidgetData.act(this, "yes", value, JSONObject().put("mode", "remind")); finish() }
    }
    override fun onSharedPreferenceChanged(prefs: SharedPreferences?, key: String?) { if (action == "others" && key == "agents") others() }
    override fun onSaveInstanceState(state: Bundle) {
        super.onSaveInstanceState(state)
        state.putString("action", action); state.putString("value", value); state.putInt("day", day)
        state.putString("text", editor?.text?.toString())
    }
    override fun onStop() {
        if (action in setOf("caption","review") && editor != null) WidgetNotes.caption(this, value, editor!!.text.toString())
        super.onStop()
    }
    override fun onDestroy() {
        unregisterReceiver(receiver); widgetPrefs().unregisterOnSharedPreferenceChangeListener(this)
        main.removeCallbacksAndMessages(null)
        super.onDestroy()
    }
}
