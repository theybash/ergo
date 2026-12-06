package dev.ergo.app

import android.appwidget.AppWidgetManager
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Color
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.view.View
import android.widget.RemoteViews
import androidx.core.content.ContextCompat
import java.util.Locale

// The launcher's Chronometer keeps time, including during sleep. While the screen is on,
// send the matching Instrument Serif glyph IDs. Static font files cannot load in the launcher.
internal class WidgetClock(private val c: Context, private val base: Long, private val color: Int) {
    private val main = Handler(Looper.getMainLooper())
    private val manager = AppWidgetManager.getInstance(c)
    private val component = ComponentName(c, RecorderWidget::class.java)
    private val power = c.getSystemService(PowerManager::class.java)
    private val ticker = object : Runnable {
        override fun run() {
            val visible = power.isInteractive
            val views = RemoteViews(c.packageName, R.layout.widget_recording)
            decorate(views, base, color, visible)
            manager.partiallyUpdateAppWidget(manager.getAppWidgetIds(component), views)
            if (visible) main.postDelayed(this, 1000 - (SystemClock.elapsedRealtime() - base) % 1000)
        }
    }
    private val screen = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            main.removeCallbacks(ticker)
            ticker.run()
        }
    }
    fun start() {
        ContextCompat.registerReceiver(c, screen, IntentFilter(Intent.ACTION_SCREEN_ON).apply { addAction(Intent.ACTION_SCREEN_OFF) },
            ContextCompat.RECEIVER_NOT_EXPORTED)
        ticker.run()
    }
    fun stop() { main.removeCallbacks(ticker); c.unregisterReceiver(screen) }
    companion object {
        val places = intArrayOf(R.id.digit_0, R.id.digit_1, R.id.digit_2, R.id.digit_3, R.id.digit_4)
        private val glyph = intArrayOf(R.drawable.widget_digit_0, R.drawable.widget_digit_1, R.drawable.widget_digit_2,
            R.drawable.widget_digit_3, R.drawable.widget_digit_4, R.drawable.widget_digit_5, R.drawable.widget_digit_6,
            R.drawable.widget_digit_7, R.drawable.widget_digit_8, R.drawable.widget_digit_9)
        fun decorate(v: RemoteViews, base: Long, color: Int, visible: Boolean) {
            val seconds = ((SystemClock.elapsedRealtime() - base) / 1000).coerceIn(0, 3599)
            v.setTextColor(R.id.rec_clock, if (visible) Color.TRANSPARENT else color)
            v.setViewVisibility(R.id.clock_digits, if (visible) View.VISIBLE else View.GONE)
            if (!visible) return
            val stamp = String.format(Locale.ROOT, "%d:%02d", seconds / 60, seconds % 60)
            places.forEachIndexed { index, id ->
                val ch = stamp.getOrNull(index)
                v.setViewVisibility(id, if (ch == null) View.GONE else View.VISIBLE)
                if (ch != null) {
                    v.setImageViewResource(id, if (ch == ':') R.drawable.widget_digit_colon else glyph[ch - '0'])
                    v.setInt(id, "setColorFilter", color)
                }
            }
        }
    }
}
