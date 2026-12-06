package dev.ergo.app

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.Typeface
import android.net.Uri
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import kotlin.math.roundToInt

data class WidgetAgent(val id: String, val name: String) {
    val art get() = name.lowercase(Locale.ROOT).replace('-', '_')
}

internal object WidgetArt {
    val paper = Color.rgb(243, 236, 223)
    val ink = Color.rgb(30, 22, 20)
    val rose = Color.rgb(226, 89, 88)
    val dim = Color.rgb(168, 162, 158)

    private fun resource(c: Context, name: String) = c.resources.getIdentifier("widget_" + name, "drawable", c.packageName)
    private fun file(c: Context, id: String) = File(c.filesDir, "widget-faces/" + Uri.encode(id) + ".png")

    fun cacheFace(c: Context, agent: WidgetAgent) {
        if (resource(c, "face_" + agent.art) != 0 || file(c, agent.id).isFile) return
        val dest = file(c, agent.id)
        val conn = URL(Daemon.base + "/file/" + Uri.encode(agent.id) + "/avatar.png").openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 3000
            conn.readTimeout = 5000
            if (conn.responseCode != 200) return
            val bmp = conn.inputStream.use { BitmapFactory.decodeStream(it) } ?: return
            dest.parentFile?.mkdirs()
            val temp = File.createTempFile("face", ".tmp", dest.parentFile)
            try {
                temp.outputStream().use { Bitmap.createScaledBitmap(bmp, 96, 96, true).compress(Bitmap.CompressFormat.PNG, 100, it) }
                temp.renameTo(dest)
            } finally { temp.delete() }
        } finally { conn.disconnect() }
    }

    fun face(c: Context, a: WidgetAgent): Bitmap {
        val id = resource(c, "face_" + a.art)
        if (id != 0) return BitmapFactory.decodeResource(c.resources, id)
        val cached = file(c, a.id)
        if (cached.isFile) BitmapFactory.decodeFile(cached.path)?.let { return it }
        val bmp = Bitmap.createBitmap(48, 48, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.HSVToColor(floatArrayOf((a.id.hashCode() and 0xffff) % 360f, .40f, .34f)))
        val pen = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = paper; textSize = 26f; typeface = Typeface.SERIF; textAlign = Paint.Align.CENTER
        }
        canvas.drawText(a.name.take(1).uppercase(), 24f, 33f, pen)
        return bmp
    }

    // Keep each art pixel square and pin the face to the lower left as the card grows.
    fun field(c: Context, a: WidgetAgent, width: Int, height: Int, column: Boolean = false): Bitmap {
        val scale = if (column) 2 else 3
        val w = (width / scale).coerceIn(1, 360)
        val h = (height / scale).coerceIn(1, 360)
        val id = resource(c, a.art + if (column) "_col" else "_offer")
        val source = if (id != 0) BitmapFactory.decodeResource(c.resources, id) else null
        val portrait = if (source == null) face(c, a) else null
        val out = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(out)
        if (source == null) {
            canvas.drawColor(portrait!!.getPixel(0, 0))
            canvas.drawBitmap(portrait, null, Rect(0, h - 32, 32, h), null)
        } else {
            val sw = source.width
            val sh = source.height
            val faceEnd = if (column) 36 else 32
            val right = (sw - faceEnd).coerceAtLeast(1)
            val pixels = IntArray(w * h)
            for (y in 0 until h) {
                val sy = (y - h + sh).coerceIn(0, sh - 1)
                for (x in 0 until w) {
                    val sx = if (x < sw) x else faceEnd + (x - sw) % right
                    pixels[y * w + x] = source.getPixel(sx, sy)
                }
            }
            out.setPixels(pixels, 0, w, 0, 0, w, h)
        }
        return Bitmap.createScaledBitmap(out, w * scale * 2, h * scale * 2, false)
    }

    fun foreground(c: Context, a: WidgetAgent): Int {
        val portrait = face(c, a)
        val background = Color.luminance(portrait.getPixel(portrait.width / 2, 0)) + .05f
        fun contrast(text: Int): Float {
            val foreground = Color.luminance(text) + .05f
            return maxOf(foreground, background) / minOf(foreground, background)
        }
        return if (contrast(ink) > contrast(paper)) ink else paper
    }

    fun wave(color: Int): Bitmap {
        val heights = intArrayOf(1,1,3,1,3,5,3,7,5,9,5,3,7,11,7,13,9,5,9,7,3)
        val bmp = Bitmap.createBitmap(123, 39, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        val pen = Paint().apply { this.color = color }
        heights.forEachIndexed { i, height ->
            pen.alpha = (55 + 200 * i / 20f).roundToInt()
            val half = height * 1.5f
            canvas.drawRect(i * 6f, 19.5f - half, i * 6f + 3f, 19.5f + half, pen)
        }
        return bmp
    }
}
