package dev.ergo.app

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/* Calls by Firebase push, the way WhatsApp rings. The live stream (Notices) carries each ring too,
   but Android cuts that stream while the phone sleeps, and a ring then took about 15 seconds. A
   high priority FCM data message wakes the app at once, even from a cold start, and the ring goes
   through the same DeskCall.ring: the ringtone, the call screen, and a call the phone system
   knows (DeskTelecom). DeskCall rings once per call id, so the push and the stream never ring
   twice.

   The daemon sends data messages only (commandcenter/fcm.py), never a notification message, so
   Android never shows a banner of its own. Without google-services.json in the build, Firebase
   does not start, no token is sent, and calls ring by the stream alone, as before. */
class CallPush : FirebaseMessagingService() {

    override fun onNewToken(token: String) {
        sendToken(applicationContext, token, tokenGeneration.incrementAndGet(), force = true)
    }

    override fun onMessageReceived(msg: RemoteMessage) {
        WidgetData.refresh(applicationContext)
        val d = msg.data
        if (d["kind"] != "ring") return
        val r = JSONObject()
            .put("id", d["id"].orEmpty())
            .put("call", d["call"].orEmpty())
            .put("agent", d["agent"].orEmpty())
            .put("agent_id", d["agent_id"].orEmpty())
            .put("text", d["text"].orEmpty())
            .put("count", d["count"]?.toIntOrNull() ?: 1)
            .put("at", d["at"]?.toDoubleOrNull() ?: (System.currentTimeMillis() / 1000.0))
        val ctx = applicationContext
        Log.i(TAG, "a ring by push: ${r.optString("call")}")
        main.post { DeskCall.ring(ctx, r) }
        // The service, started now while a high priority message lets the app start one from the
        // background. It holds the ring as a phone call service and opens the stream.
        CommandService.refresh(ctx)
    }

    companion object {
        private const val TAG = "CCPush"
        private const val PREFS = "push"
        private const val RESEND_MS = 24 * 3600 * 1000L
        private val main = Handler(Looper.getMainLooper())
        private val tokenGeneration = AtomicInteger()
        private val sender = Executors.newSingleThreadExecutor { Thread(it, "cc-push-token") }

        /* At each start of the app or its service: the phone's FCM address to the daemon, when it
           is new or a day old. */
        fun register(ctx: Context) {
            val app = ctx.applicationContext
            val generation = tokenGeneration.get()
            try {
                FirebaseMessaging.getInstance().token
                    .addOnSuccessListener { sendToken(app, it, generation, force = false) }
                    .addOnFailureListener { Log.i(TAG, "no FCM token: $it") }
            } catch (e: Throwable) {
                // No google-services.json in this build: Firebase did not start.
                Log.i(TAG, "Firebase is off: $e")
            }
        }

        private fun sendToken(ctx: Context, token: String, generation: Int, force: Boolean) {
            sender.execute {
                if (generation != tokenGeneration.get()) return@execute
                val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                val fresh = prefs.getString("sent", null) == token &&
                    System.currentTimeMillis() - prefs.getLong("at", 0L) < RESEND_MS
                if (fresh && !force) return@execute
                try {
                    val c = URL(Daemon.phone + "/fcm-token").openConnection() as HttpURLConnection
                    val code = try {
                        c.connectTimeout = 8000; c.readTimeout = 8000
                        c.requestMethod = "POST"; c.doOutput = true
                        c.setRequestProperty("Content-Type", "application/json")
                        c.outputStream.use { it.write(JSONObject().put("token", token).toString().toByteArray()) }
                        c.responseCode
                    } finally { c.disconnect() }
                    if (code in 200..299) {
                        prefs.edit().putString("sent", token).putLong("at", System.currentTimeMillis()).apply()
                    } else {
                        Log.i(TAG, "the daemon did not take the token: $code")
                    }
                } catch (e: Exception) {
                    Log.i(TAG, "the token did not reach the laptop: ${e.javaClass.simpleName}")
                }
            }
        }
    }
}

/* While the call rings, the work that used to wait for Answer starts. No audio goes anywhere and
   the microphone stays closed until he answers.

   1. A small request to the daemon. A sleeping phone's tailnet path and TLS are cold, and the
      first request after sleep is the slow one; this pays that cost during the ring.
   2. A console already loaded is told a ring is up ({do: "ring"}): it asks the daemon's door for
      this call now, and fetches the agent's recorded greeting, so Answer finds both ready
      (voiceSession.js, prepareRing). */
object CallWarm {

    private const val TAG = "CCWarm"

    fun start(ctx: Context, r: JSONObject) {
        Thread({
            try {
                val c = URL(Daemon.base + "/app/version.json").openConnection() as HttpURLConnection
                c.connectTimeout = 8000; c.readTimeout = 8000
                c.useCaches = false
                val code = c.responseCode
                c.inputStream.use { it.readBytes() }
                c.disconnect()
                Log.i(TAG, "the daemon answered the warm up: $code")
            } catch (e: Throwable) {
                Log.i(TAG, "the warm up did not reach the laptop: $e")
            }
        }, "cc-call-warm").start()
        CCNativePlugin.send(JSONObject().put("do", "ring").put("call", r.optString("call"))
            .put("agent", r.optString("agent_id")))
        // The NativeCall spike, when its switch is on: the door, the connection and the offer,
        // all made during the ring. Off, this does nothing.
        NativeCall.prepare(ctx, r)
    }
}
