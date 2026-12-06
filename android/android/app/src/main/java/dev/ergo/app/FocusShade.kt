package dev.ergo.app

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.Space
import android.widget.TextView
import androidx.core.content.res.ResourcesCompat

internal fun timeOnApp(minutes: Int, appName: String): String {
    if (minutes <= 0) return if (appName.isBlank()) "" else "Just opened $appName."
    val minuteWord = listOf("Zero", "One", "Two", "Three", "Four", "Five", "Six",
        "Seven", "Eight", "Nine", "Ten").getOrNull(minutes) ?: minutes.toString()
    val unit = if (minutes == 1) "minute" else "minutes"
    return "$minuteWord $unit " + if (appName.isBlank()) "here." else "on $appName."
}

internal fun focusShade(
    context: Context,
    heading: String,
    reason: String,
    time: String,
    action: String,
    onTap: () -> Unit,
    onDismiss: () -> Unit,
): View {
    val density = context.resources.displayMetrics.density
    fun px(dp: Int) = (dp * density).toInt()
    val mint = Color.parseColor("#58D1AC")
    val quiet = Color.parseColor("#ABA59C")
    val serif = ResourcesCompat.getFont(context, R.font.instrument_serif_regular)
    val sans = ResourcesCompat.getFont(context, R.font.inter_medium)
    val match = ViewGroup.LayoutParams.MATCH_PARENT
    val wrap = ViewGroup.LayoutParams.WRAP_CONTENT

    val body = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER_HORIZONTAL
        setPadding(px(32), 0, px(32), px(37))
        setBackgroundColor(Color.parseColor("#0F0E0D"))
    }
    fun space(weight: Float) {
        body.addView(Space(context), LinearLayout.LayoutParams(1, 0, weight))
    }
    fun text(value: CharSequence, size: Float, color: Int) = TextView(context).apply {
        text = value
        textSize = size
        typeface = sans
        gravity = Gravity.CENTER
        setTextColor(color)
        includeFontPadding = false
    }

    space(0.37f)
    body.addView(object : View(context) {
        val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = mint }
        override fun onDraw(canvas: Canvas) {
            val centre = width / 2f
            canvas.drawCircle(centre, px(8).toFloat(), px(5).toFloat(), dot)
            canvas.drawCircle(centre - px(12), px(33).toFloat(), px(5).toFloat(), dot)
            canvas.drawCircle(centre + px(12), px(33).toFloat(), px(5).toFloat(), dot)
        }
    }, LinearLayout.LayoutParams(px(50), px(43)))

    body.addView(text(heading.replace(", the owner.", ",\nthe owner."), 42f, Color.parseColor("#F2EFE9")).apply {
        typeface = serif
    }, LinearLayout.LayoutParams(match, wrap).apply { topMargin = px(22) })

    val prefix = reason.removeSuffix(".")
    val reply = if (prefix.endsWith(" replied")) "$prefix while you were scrolling." else reason
    val detail = listOf(reply, time).filter { it.isNotBlank() }.joinToString("\n")
    if (detail.isNotBlank()) body.addView(text(detail, 16f, quiet).apply { setLineSpacing(px(4).toFloat(), 1f) },
        LinearLayout.LayoutParams(match, wrap).apply { topMargin = px(16) })

    space(0.63f)
    body.addView(text(action, 16f, Color.parseColor("#102019")).apply {
        background = GradientDrawable().apply { cornerRadius = px(14).toFloat(); setColor(mint) }
        setOnClickListener { onTap() }
    }, LinearLayout.LayoutParams(match, px(54)))
    body.addView(text("Not now, 15 minutes", 15f, Color.parseColor("#8F8A81")).apply {
        setOnClickListener { onDismiss() }
    }, LinearLayout.LayoutParams(match, px(44)).apply { topMargin = px(6) })
    return body
}
