package dev.ergo.app

import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/* Only ids and acknowledgements live here. A swipe while offline must stay dismissed. */
object ReminderNotes {
    const val EXTRA_ID = "reminder_note"
    private val io = Executors.newSingleThreadExecutor()
    private val sending = AtomicBoolean(false)
    private fun prefs(ctx: Context) = ctx.getSharedPreferences("reminder_notes", Context.MODE_PRIVATE)

    @Synchronized fun seen(ctx: Context, id: String): Boolean =
        id in (prefs(ctx).getStringSet("seen", emptySet()) ?: emptySet())

    @Synchronized fun record(ctx: Context, id: String, action: String) {
        if (!id.matches(Regex("[a-f0-9]{10}"))) return
        val p = prefs(ctx)
        val seen = (p.getStringSet("seen", emptySet()) ?: emptySet()).toMutableSet()
        seen.add(id)
        val pending = JSONObject(p.getString("pending", "{}") ?: "{}")
        if (pending.optString(id) != "dismissed") pending.put(id, action)
        p.edit().putStringSet("seen", seen).putString("pending", pending.toString()).commit()
        flush(ctx)
    }

    @Synchronized fun reconcile(ctx: Context, waiting: Set<String>) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        for (n in nm.activeNotifications) {
            if (n.notification.channelId == Notices.CHANNEL_REMINDERS && n.tag?.removePrefix("brief:") !in waiting) {
                nm.cancel(n.tag, n.id)
            }
        }
        ReminderOverlay.keepOnly(waiting)
        val p = prefs(ctx)
        val pending = JSONObject(p.getString("pending", "{}") ?: "{}")
        val keep = (p.getStringSet("seen", emptySet()) ?: emptySet()).filter { it in waiting || pending.has(it) }.toSet()
        p.edit().putStringSet("seen", keep).apply()
        flush(ctx)
    }

    fun flush(ctx: Context) {
        if (!sending.compareAndSet(false, true)) return
        val app = ctx.applicationContext
        io.execute {
            try {
                val pending = synchronized(this) { JSONObject(prefs(app).getString("pending", "{}") ?: "{}") }
                for (id in pending.keys()) {
                    val action = pending.getString(id)
                    val c = URL(Daemon.phone + "/note/$id/$action").openConnection() as HttpURLConnection
                    try {
                        c.requestMethod = "POST"
                        c.connectTimeout = 5000
                        c.readTimeout = 5000
                        c.doOutput = true
                        c.setRequestProperty("Content-Type", "application/json")
                        c.outputStream.use { it.write("{}".toByteArray()) }
                        if (c.responseCode !in 200..299) break
                        synchronized(this) {
                            val p = prefs(app)
                            val latest = JSONObject(p.getString("pending", "{}") ?: "{}")
                            if (latest.optString(id) == action) latest.remove(id)
                            p.edit().putString("pending", latest.toString()).commit()
                        }
                    } finally { c.disconnect() }
                }
            } catch (_: Exception) {
                // The next stream event or app open retries the saved acknowledgement.
            } finally { sending.set(false) }
        }
    }
}

class ReminderDismiss : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val id = intent.getStringExtra(ReminderNotes.EXTRA_ID) ?: return
        ReminderNotes.record(context, id, "dismissed")
    }
}
