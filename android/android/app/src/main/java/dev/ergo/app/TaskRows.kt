package dev.ergo.app

import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.TypedValue
import android.view.View
import android.widget.RemoteViews
import android.widget.RemoteViewsService
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

class TaskRows : RemoteViewsService() {
    internal data class Row(val section: String? = null, val task: JSONObject? = null,
        val date: LocalDate? = null, val time: String = "", val late: Boolean = false) {
        fun height(compact: Boolean) = when {
            section == null -> if (compact) 45 else 55
            compact -> 26
            else -> 32
        }
    }
    internal companion object {
        fun list(c: Context): List<Row> {
            val now = Instant.now()
            val zone = ZoneId.systemDefault()
            val today = now.atZone(zone).toLocalDate()
            val cards = WidgetData.cards(c).filter { it.optString("agent") == "owner" && it.optString("state") in setOf("mine", "owed") }
                .sortedWith(compareBy({ it.optLong("due").takeIf { due -> due > 0 } ?: Long.MAX_VALUE }, { it.optLong("created") }))
            val groups = linkedMapOf<String, MutableList<Row>>()
            for (card in cards) {
                val at = card.optLong("due").takeIf { it > 0 }?.let { Instant.ofEpochSecond(it).atZone(zone) }
                val date = at?.toLocalDate()
                val late = at?.toInstant()?.isBefore(now) == true
                val section = when { late -> "LATE"; date == today -> "TODAY"; date == null -> "NO DAY"; else -> "LATER" }
                val stamp = when {
                    at == null -> ""
                    date == today -> at.format(DateTimeFormatter.ofPattern("HH:mm"))
                    else -> at.format(DateTimeFormatter.ofPattern(if (date!!.isBefore(today.minusDays(6)) || date.isAfter(today.plusDays(6))) "d MMM" else "EEE", Locale.getDefault()))
                }
                groups.getOrPut(section) { mutableListOf() }.add(Row(task = card, date = date, time = stamp, late = late))
            }
            return groups.flatMap { (name, rows) ->
                listOf(Row(section = if (name == "LATE") rows.size.toString() + " LATE" else name, late = name == "LATE")) + rows
            }
        }
    }

    override fun onGetViewFactory(intent: Intent): RemoteViewsFactory = object : RemoteViewsFactory {
        private var rows = emptyList<Row>()
        private val width = intent.getIntExtra("width", 312)
        private val compact = intent.getBooleanExtra("compact", false)
        override fun onCreate() { rows = list(this@TaskRows) }
        override fun onDataSetChanged() { rows = list(this@TaskRows) }
        override fun onDestroy() { rows = emptyList() }
        override fun getCount() = rows.size
        override fun hasStableIds() = true
        override fun getItemId(position: Int): Long {
            val r = rows.getOrNull(position) ?: return -1
            return r.task?.optString("id")?.toLongOrNull(16) ?: (r.section ?: r.task?.optString("id")).hashCode().toLong()
        }
        override fun getViewTypeCount() = 2
        override fun getLoadingView(): RemoteViews? = null
        override fun getViewAt(position: Int): RemoteViews? {
            val r = rows.getOrNull(position) ?: return null
            val card = r.task ?: return RemoteViews(packageName, R.layout.widget_section).apply {
                if (Build.VERSION.SDK_INT >= 31) setViewLayoutHeight(R.id.section, (r.height(compact) - 1).toFloat(), TypedValue.COMPLEX_UNIT_DIP)
                words(this@TaskRows, R.id.section, r.section.orEmpty(), width - 36, r.height(compact) - 5, 10.5f, R.font.widget_mono,
                    if (r.late) WidgetArt.rose else 0xff928a82.toInt(), spaced = true)
            }
            val id = card.getString("id")
            return RemoteViews(packageName, R.layout.widget_task).apply {
                if (Build.VERSION.SDK_INT >= 31) setViewLayoutHeight(R.id.task_content, (r.height(compact) - 1).toFloat(), TypedValue.COMPLEX_UNIT_DIP)
                val done = card.optBoolean("checked")
                words(this@TaskRows, R.id.task_title, card.optString("title"), (width - 131).coerceAtLeast(45),
                    42, 14.5f, color = if (done) WidgetArt.dim else 0xffece7e0.toInt(), lines = 2, top = true, strike = done)
                words(this@TaskRows, R.id.task_time, r.time, 47, 19, 11.5f, R.font.widget_mono,
                    if (r.late) WidgetArt.rose else WidgetArt.dim)
                val owner = if (card.optString("by", "owner") == "owner") "" else card.optString("owner", card.optString("by"))
                setViewVisibility(R.id.task_face, if (owner.isBlank()) View.INVISIBLE else View.VISIBLE)
                if (owner.isNotBlank()) imageData(R.id.task_face, WidgetArt.face(this@TaskRows, WidgetData.agent(this@TaskRows, owner, card.optString("owner_name"))))
                setInt(R.id.tick_mark, "setBackgroundResource", if (done) R.drawable.widget_checked else R.drawable.widget_ring)
                val local = id.startsWith("local-")
                setViewVisibility(R.id.task_tick, if (local) View.INVISIBLE else View.VISIBLE)
                setOnClickFillInIntent(R.id.task_row, Intent().putExtra("rowAction", if (local) "pending" else "todo").putExtra("value", id))
                setOnClickFillInIntent(R.id.task_tick, Intent().putExtra("rowAction", if (done) "done" else "tick").putExtra("value", id))
                setContentDescription(R.id.task_tick, "Tick " + card.optString("title"))
            }
        }
    }
}
