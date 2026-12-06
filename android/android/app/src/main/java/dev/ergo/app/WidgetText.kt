package dev.ergo.app

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.drawable.Icon
import java.io.ByteArrayOutputStream
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import android.util.TypedValue
import android.widget.RemoteViews
import kotlin.math.ceil
import kotlin.math.roundToInt

private val spaceBeforeLastWord = Regex("""\s+(?=\S+$)""")

// Launcher layouts cannot load an app's font files. Draw static type here and keep its spoken label.
internal fun RemoteViews.words(c: Context, id: Int, text: String, width: Int, height: Int,
    size: Float, font: Int = R.font.widget_inter, color: Int = 0xffece7e0.toInt(),
    lines: Int = 1, top: Boolean = false, center: Boolean = false, spaced: Boolean = false, strike: Boolean = false) {
    val scale = c.resources.displayMetrics.density.coerceAtMost(2f)
    val px = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, size, c.resources.displayMetrics)
    val pen = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply {
        typeface = c.resources.getFont(font)
        textSize = px * scale / c.resources.displayMetrics.density
        this.color = color
        isStrikeThruText = strike
    }
    val label = when {
        id == R.id.offer_title -> text.trimEnd().replace(spaceBeforeLastWord, "\u00a0")
        spaced -> text.toCharArray().joinToString("\u200a")
        else -> text
    }
    val maxWidth = if (width > 0) (width * scale).roundToInt() else 1500
    val w = if (width == 0 || id == R.id.rec_prompt) minOf(maxWidth, ceil(pen.measureText(label)).toInt() + 2) else maxWidth
    val h = (height * scale).roundToInt().coerceAtLeast(1)
    val bmp = Bitmap.createBitmap(w.coerceIn(1, 1500), h.coerceAtMost(600), Bitmap.Config.ARGB_8888)
    bmp.density = (scale * 160).roundToInt()
    val breaks = if (id == R.id.offer_title) Layout.BREAK_STRATEGY_BALANCED else Layout.BREAK_STRATEGY_SIMPLE
    val layout = StaticLayout.Builder.obtain(label, 0, label.length, pen, bmp.width)
        .setAlignment(if (center) Layout.Alignment.ALIGN_CENTER else Layout.Alignment.ALIGN_NORMAL)
        .setIncludePad(false).setMaxLines(lines).setEllipsize(TextUtils.TruncateAt.END)
        .setBreakStrategy(breaks).setHyphenationFrequency(Layout.HYPHENATION_FREQUENCY_NONE).build()
    val canvas = Canvas(bmp)
    if (!top) canvas.translate(0f, ((bmp.height - layout.height) / 2f).coerceAtLeast(0f))
    layout.draw(canvas)
    if (id == R.id.task_title || id == R.id.task_time || id == R.id.section) imageData(id, bmp)
    else setImageViewBitmap(id, bmp)
    setContentDescription(id, text)
}


// A collection row travels through the service and the launcher separately. An encoded icon
// owns its pixels across both parcels, including when Android converts the list on API 35.
internal fun RemoteViews.imageData(id: Int, bitmap: Bitmap) {
    val bytes = ByteArrayOutputStream().apply { bitmap.compress(Bitmap.CompressFormat.PNG, 100, this) }.toByteArray()
    setImageViewIcon(id, Icon.createWithData(bytes, 0, bytes.size))
}
