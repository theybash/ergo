package dev.ergo.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.widget.RemoteViews
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.roundToInt

internal fun sheetIntent(c: Context, action: String, value: String = "") =
    Intent(c, WidgetSheet::class.java).setAction(action).putExtra("value", value)
        .setData(Uri.Builder().scheme("ergo-widget").authority(action).appendPath(value).build())
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS)

private fun tap(c: Context, action: String, value: String = "") =
    PendingIntent.getActivity(c, 0, sheetIntent(c, action, value), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

internal fun openWidgetItem(c: Context, page: String, id: String = "") {
    c.startActivity(Intent(c, ConsoleActivity::class.java)
        .putExtra(ConsoleActivity.EXTRA_GO, "widget/" + page + "/" + id)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
}

abstract class ErgoWidget : AppWidgetProvider() {
    override fun onUpdate(c: Context, manager: AppWidgetManager, ids: IntArray) {
        WidgetNotes.recover(c)
        for (id in ids) draw(c, manager, id)
        WidgetData.schedule(c)
        WidgetData.refresh(c)
    }
    override fun onAppWidgetOptionsChanged(c: Context, manager: AppWidgetManager, id: Int, options: Bundle) = draw(c, manager, id)

    internal abstract fun views(c: Context, id: Int, width: Int, height: Int): RemoteViews

    private fun draw(c: Context, m: AppWidgetManager, id: Int) {
        val o = m.getAppWidgetOptions(id)
        val portrait = c.resources.configuration.orientation != Configuration.ORIENTATION_LANDSCAPE
        val w = o.getInt(if (portrait) AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH else AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH)
        val h = o.getInt(if (portrait) AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT else AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT)
        m.updateAppWidget(id, views(c, id, if (w > 0) w else 312, if (h > 0) h else if (this is TasksWidget) 330 else 168))
        if (this is TasksWidget) m.notifyAppWidgetViewDataChanged(id, R.id.task_list)
    }

    companion object {
        private val main = Handler(Looper.getMainLooper())
        private val redrawPending = AtomicBoolean()
        private val providers = listOf(TasksWidget(), RecorderWidget(), OffersWidget())
        fun installed(c: Context): Boolean {
            val m = AppWidgetManager.getInstance(c)
            return providers.any { m.getAppWidgetIds(ComponentName(c, it.javaClass)).isNotEmpty() }
        }
        fun redraw(c: Context) {
            if (!redrawPending.compareAndSet(false, true)) return
            val app = c.applicationContext
            // Android can bind TaskRows during an update. Its service needs the main thread.
            main.post {
                redrawPending.set(false)
                val m = AppWidgetManager.getInstance(app)
                for (p in providers) for (id in m.getAppWidgetIds(ComponentName(app, p.javaClass))) p.draw(app, m, id)
            }
        }
    }
}

class TasksWidget : ErgoWidget() {
    override fun onReceive(c: Context, intent: Intent) {
        super.onReceive(c, intent)
        if (intent.action in setOf(Intent.ACTION_DATE_CHANGED, Intent.ACTION_TIME_CHANGED, Intent.ACTION_TIMEZONE_CHANGED)) redraw(c)
    }
    override fun views(c: Context, id: Int, width: Int, height: Int): RemoteViews {
        val rows = TaskRows.list(c)
        val compact = height < 300 && Build.VERSION.SDK_INT >= 31
        return RemoteViews(c.packageName, R.layout.widget_tasks).apply {
            words(c, R.id.task_header_title, "Tasks", 0, 40, 28f, R.font.instrument_serif_regular)
            words(c, R.id.widget_date, LocalDate.now().format(DateTimeFormatter.ofPattern("EEE d MMM", Locale.getDefault())),
                (width - 143).coerceAtLeast(45), 40, 16.5f, R.font.instrument_serif_italic, 0xff89817a.toInt())
            setOnClickPendingIntent(R.id.task_heading, tap(c, "todo"))
            setOnClickPendingIntent(R.id.task_add, tap(c, "add"))
            val source = Intent(c, TaskRows::class.java).setData(Uri.parse("ergo-widget://list/$id/$width/$compact"))
                .putExtra("width", width).putExtra("compact", compact)
            setRemoteAdapter(R.id.task_list, source)
            val template = Intent(c, WidgetSheet::class.java).setData(Uri.parse("ergo-widget://row/" + id))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS)
            val mutable = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
            setPendingIntentTemplate(R.id.task_list, PendingIntent.getActivity(c, id, template, PendingIntent.FLAG_UPDATE_CURRENT or mutable))
            val loaded = c.widgetPrefs().getBoolean("loaded", false)
            words(c, R.id.task_empty, if (loaded) "Nothing due." else "Waiting for Ergo", width - 36, 34, 24f, R.font.instrument_serif_regular, WidgetArt.dim)
            setEmptyView(R.id.task_list, R.id.task_empty)
            val overflow = rows.sumOf { it.height(compact) } > height - 56
            setViewVisibility(R.id.task_footer, if (overflow) View.VISIBLE else View.GONE)
            var bottomPadding = 0
            if (overflow) {
                val available = (height - 91).coerceAtLeast(0)
                bottomPadding = available
                var used = 0
                var visible = 0
                for ((index, row) in rows.withIndex()) {
                    used += row.height(compact)
                    if (used > available) break
                    if (row.task != null) {
                        visible = index + 1
                        bottomPadding = available - used
                    }
                }
                val hidden = rows.drop(visible)
                val today = LocalDate.now()
                val week = hidden.count { row -> row.date?.let { it.isAfter(today) && !it.isAfter(today.plusDays(7)) } == true }
                val summary = if (week > 0) week.toString() + " later this week" else hidden.count { it.task != null }.toString() + " more"
                val footerSize = 12f
                words(c, R.id.more_tasks, summary, (width - 104).coerceAtLeast(70), 34, footerSize, color = WidgetArt.dim)
                words(c, R.id.task_footer_open, "Open all", 0, 34, footerSize, color = WidgetArt.dim)
                setOnClickPendingIntent(R.id.task_footer, tap(c, "todo"))
            }
            setViewPadding(R.id.task_list, 0, 0, 0, (bottomPadding * c.resources.displayMetrics.density).roundToInt())
        }
    }
}

private val colButtons = intArrayOf(R.id.pick_1, R.id.pick_2, R.id.pick_3, R.id.pick_4)
private val colLabels = intArrayOf(R.id.col_1, R.id.col_2, R.id.col_3, R.id.col_4)
private val colFields = intArrayOf(R.id.field_1, R.id.field_2, R.id.field_3, R.id.field_4)

class RecorderWidget : ErgoWidget() {
    override fun views(c: Context, id: Int, width: Int, height: Int): RemoteViews {
        val active = WidgetNotes.current(c)
        if (active != null && active.stage == "recording") {
            val a = WidgetData.agent(c, active.agent)
            return RemoteViews(c.packageName, R.layout.widget_recording).apply {
                setImageViewBitmap(R.id.agent_field, WidgetArt.field(c, a, width, height))
                val fg = WidgetArt.foreground(c, a)
                words(c, R.id.agent_name, a.name, 97, 17, 13f, R.font.inter_medium, fg)
                words(c, R.id.agent_status, "gets it", 97, 15, 12f, color = (fg and 0xffffff) or 0xb3000000.toInt())
                WidgetClock.decorate(this, active.started, fg, c.getSystemService(android.os.PowerManager::class.java).isInteractive)
                setChronometer(R.id.rec_clock, active.started, null, true)
                setImageViewBitmap(R.id.rec_wave, WidgetArt.wave(fg))
                if (height < 144 && Build.VERSION.SDK_INT >= 31) {
                    val dp = android.util.TypedValue.COMPLEX_UNIT_DIP
                    setViewLayoutWidth(R.id.rec_stop, 44f, dp)
                    setViewLayoutHeight(R.id.rec_stop, 44f, dp)
                    setViewLayoutMargin(R.id.rec_stop, RemoteViews.MARGIN_BOTTOM, 8f, dp)
                    setViewLayoutHeight(R.id.clock_digits, 48f, dp)
                    for (digit in WidgetClock.places) setViewLayoutHeight(digit, 48f, dp)
                    setTextViewTextSize(R.id.rec_clock, android.util.TypedValue.COMPLEX_UNIT_SP, 44f)
                }
                setOnClickPendingIntent(R.id.rec_stop, tap(c, "stop", active.id))
            }
        }
        val feedback = WidgetNotes.pickerFeedback(c)
        return RemoteViews(c.packageName, R.layout.widget_picker).apply {
            setViewVisibility(R.id.rec_undo, View.GONE)
            setOnClickPendingIntent(R.id.rec_prompt, null)
            setOnClickPendingIntent(R.id.rec_undo, null)
            val ids = WidgetData.agents(c)
            val promptWidth = (width - 110).coerceAtLeast(70)
            words(c, R.id.rec_prompt, "Who gets it?", promptWidth, 44, 19f, R.font.instrument_serif_italic, WidgetArt.dim)
            for (i in colButtons.indices) {
                val a = ids.getOrNull(i)
                setViewVisibility(colButtons[i], if (a == null) View.GONE else View.VISIBLE)
                if (a == null) continue
                val columnWidth = width / minOf(ids.size, colButtons.size)
                setImageViewBitmap(colFields[i], WidgetArt.field(c, a, columnWidth, (height - 44).coerceAtLeast(1), true))
                words(c, colLabels[i], a.name, (columnWidth - 9).coerceAtLeast(20), 22, 17f,
                    R.font.instrument_serif_regular, WidgetArt.foreground(c, a))
                setOnClickPendingIntent(colButtons[i], if (active == null) tap(c, "record", a.id) else tap(c, "caption", active.id))
                setContentDescription(colButtons[i], "Record for " + a.name)
            }
            setOnClickPendingIntent(R.id.rec_others, tap(c, "others"))
            if (active != null) {
                words(c, R.id.rec_prompt, "Caption for " + WidgetData.agent(c, active.agent).name, promptWidth, 44, 18f, R.font.instrument_serif_italic)
                setOnClickPendingIntent(R.id.rec_prompt, tap(c, "caption", active.id))
            } else if (feedback != null) {
                val name = WidgetData.agent(c, feedback.agent).name
                val undo = feedback.stage == "queued"
                val message = if (undo) name + " has it ·" else "Review note for " + name
                words(c, R.id.rec_prompt, message, promptWidth - (if (undo) 25 else 0), 44, 14f, R.font.inter_medium)
                if (undo) {
                    setViewVisibility(R.id.rec_undo, View.VISIBLE)
                    setOnClickPendingIntent(R.id.rec_undo, tap(c, "undo", feedback.id))
                } else setOnClickPendingIntent(R.id.rec_prompt, tap(c, "review", feedback.id))
            }
        }
    }
}

class OffersWidget : ErgoWidget() {
    override fun views(c: Context, id: Int, width: Int, height: Int): RemoteViews {
        val accepted = WidgetData.recent(c, "yes")
        val offer = accepted ?: WidgetData.offers(c).firstOrNull() ?: return RemoteViews(c.packageName, R.layout.widget_empty).apply {
            val loaded = c.widgetPrefs().getBoolean("loaded", false)
            words(c, R.id.empty_title, if (loaded) "Nothing offered." else "Waiting for Ergo", width - 36, 38, 30f, R.font.instrument_serif_regular, WidgetArt.dim)
            words(c, R.id.empty_detail, if (loaded) "Agents offer when they find work they can do for you." else "", width - 36, 38, 12.5f, color = WidgetArt.dim, lines = 2, top = true)
            setOnClickPendingIntent(R.id.widget_root, tap(c, "offers"))
        }
        val a = WidgetData.agent(c, offer.getString("agent"), offer.optString("agent_name"))
        val offerId = offer.getString("id")
        val busy = c.widgetPrefs().getString("busyOffer", "") == offerId
        return RemoteViews(c.packageName, R.layout.widget_offer).apply {
            setImageViewBitmap(R.id.agent_field, WidgetArt.field(c, a, width, height))
            val fg = WidgetArt.foreground(c, a)
            words(c, R.id.agent_name, a.name, 97, 17, 13f, R.font.inter_medium, fg)
            val status = if (accepted != null) "is working" else if (busy) "is working" else if (offer.optBoolean("prepared")) "has it ready" else "offers"
            words(c, R.id.agent_status, status, 97, 15, 12f, color = (fg and 0xffffff) or 0xb3000000.toInt())
            words(c, R.id.offer_title, if (accepted != null) a.name + " is on it." else offer.getString("title"), (width - 126).coerceAtLeast(30), (height - 71).coerceAtLeast(24),
                if (accepted != null) 26f else 18.5f, R.font.instrument_serif_regular, fg, lines = ((height - 71) / 22).coerceIn(1, 5), top = true)
            val light = fg == WidgetArt.ink
            setInt(R.id.offer_yes, "setBackgroundResource", if (light) R.drawable.widget_dark_yes else R.drawable.widget_yes)
            words(c, R.id.offer_yes, "Yes", 62, 35, 14f, R.font.inter_medium, if (light) WidgetArt.paper else 0xff06120e.toInt(), center = true)
            words(c, R.id.offer_no, "Not now", 0, 46, 14f, R.font.inter_medium, fg)
            setOnClickPendingIntent(R.id.widget_root, tap(c, "offers", offerId))
            setViewVisibility(R.id.offer_yes, if (accepted != null) View.INVISIBLE else View.VISIBLE)
            setViewVisibility(R.id.offer_no, if (accepted != null) View.INVISIBLE else View.VISIBLE)
            setOnClickPendingIntent(R.id.offer_yes, tap(c, if (busy) "busy" else "yes", offerId))
            setOnClickPendingIntent(R.id.offer_no, tap(c, "no", offerId))
        }
    }
}
