package dev.ergo.app

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.MediaRecorder
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.util.Base64
import android.util.Log
import android.view.Gravity
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/* The earbud test: one second from a thought to the home agent, with the phone still in the pocket.

   A long press on the earbuds asks the phone for its voice command app, and a long press on the
   power button asks for its assistant. When the owner picks Ergo for either, this screen opens over
   whatever is on, even the lock screen. It buzzes, records from the earbud's microphone when one
   is connected and from the phone's otherwise, stops by itself after he goes quiet, and sends the
   words to the home agent. A tap on the screen stops it early, back throws it away.

   It is a test: if he reaches for it ten times a day for a week, a wearable is worth building.
   The daemon's log of voice notes is the count. */
class QuickNote : Activity() {

    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private lateinit var audio: AudioManager
    private lateinit var label: TextView
    private var recorder: MediaRecorder? = null
    private var file: File? = null
    private var earbud = false
    private var oldMode = AudioManager.MODE_NORMAL
    private var startedAt = 0L
    private var heardAt = 0L
    private var done = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        RecordingCache.prune(this)
        audio = getSystemService(AudioManager::class.java)
        label = TextView(this).apply {
            setTextColor(Color.WHITE)
            textSize = 18f
            gravity = Gravity.CENTER
            setPadding(48, 36, 48, 36)
            background = GradientDrawable().apply {
                setColor(Color.argb(235, 18, 18, 20))
                cornerRadius = 36f
            }
            text = "Listening..."
        }
        val root = FrameLayout(this).apply {
            setOnClickListener { finishNote() }
            addView(label, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))
        }
        setContentView(root)

        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            close("Ergo needs the microphone. Allow it in the app's settings.")
            return
        }
        earbud = routeToEarbud()
        // A headset microphone takes a moment to come up after the switch.
        main.postDelayed({ if (!done) begin() }, if (earbud) 700L else 0L)
    }

    /* The earbud's microphone, when one is connected. True when the switch went through. */
    private fun routeToEarbud(): Boolean {
        if (Build.VERSION.SDK_INT < 31) return false
        val bud = audio.availableCommunicationDevices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO }
            ?: return false
        oldMode = audio.mode
        var routed = false
        try {
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            routed = audio.setCommunicationDevice(bud)
        } catch (e: Exception) {
            Log.i(TAG, "the earbud mic would not switch on: $e")
        } finally {
            if (!routed) restoreAudioMode()
        }
        return routed
    }

    private fun unroute() {
        if (!earbud || Build.VERSION.SDK_INT < 31) return
        try {
            audio.clearCommunicationDevice()
        } catch (_: Exception) {
        } finally {
            restoreAudioMode()
            earbud = false
        }
    }

    private fun restoreAudioMode() {
        try { audio.mode = oldMode } catch (e: Exception) {
            Log.w(TAG, "the audio mode would not restore", e)
        }
    }

    private fun begin() {
        val out = File(cacheDir, "quick-note-${System.currentTimeMillis()}.m4a")
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(this) else @Suppress("DEPRECATION") MediaRecorder()
        try {
            r.setAudioSource(if (earbud) MediaRecorder.AudioSource.VOICE_COMMUNICATION else MediaRecorder.AudioSource.MIC)
            r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            r.setAudioEncodingBitRate(48_000)
            r.setAudioSamplingRate(if (earbud) 16_000 else 44_100)
            r.setMaxDuration(MAX_MS)
            r.setOutputFile(out.absolutePath)
            r.setOnInfoListener { _, what, _ ->
                if (what == MediaRecorder.MEDIA_RECORDER_INFO_MAX_DURATION_REACHED) main.post { finishNote() }
            }
            r.prepare()
            r.start()
        } catch (e: Throwable) {
            Log.w(TAG, "the mic would not start", e)
            try { r.release() } catch (_: Throwable) { }
            out.delete()
            close("The microphone is busy right now.")
            return
        }
        recorder = r
        file = out
        startedAt = SystemClock.elapsedRealtime()
        label.text = if (earbud) "Listening on your earbuds..." else "Listening..."
        buzz()
        main.postDelayed(watch, 100)
    }

    /* Every 100 ms: once he has spoken, a quiet stretch ends the note; no speech at all in the
       first seconds ends it with nothing sent. */
    private val watch = object : Runnable {
        override fun run() {
            val r = recorder ?: return
            val level = try { (r.maxAmplitude / 12_000f).coerceIn(0f, 1f) } catch (_: Throwable) { 0f }
            val now = SystemClock.elapsedRealtime()
            if (level > SPEECH) heardAt = now
            when {
                heardAt == 0L && now - startedAt > WAIT_MS -> { drop(); close("Nothing heard") }
                heardAt != 0L && now - heardAt > QUIET_MS -> finishNote()
                else -> main.postDelayed(this, 100)
            }
        }
    }

    /* Stops and sends what was said. */
    private fun finishNote() {
        if (done) return
        val f = stop()
        if (f == null || heardAt == 0L) {
            f?.delete()
            close("Nothing heard")
            return
        }
        done = true
        label.text = "Sending to your assistant..."
        buzz()
        io.execute {
            val said = try { send(f) } catch (e: Throwable) {
                Log.i(TAG, "the note did not send: $e")
                "Ergo could not be reached. Nothing was sent."
            } finally { f.delete() }
            main.post { if (!isFinishing && !isDestroyed) close(said) }
        }
    }

    private fun drop() {
        stop()?.delete()
    }

    private fun stop(): File? {
        main.removeCallbacks(watch)
        val r = recorder ?: return null
        recorder = null
        val f = file
        file = null
        val ok = try { r.stop(); true } catch (_: Throwable) { false }
        try { r.release() } catch (_: Throwable) { }
        unroute()
        if (!ok) { f?.delete(); return null }
        return f
    }

    /* The note to the daemon, which writes it down and sends it to the home agent. Its answer is shown. */
    private fun send(f: File): String {
        val body = JSONObject()
            .put("mime", "audio/mp4")
            .put("audio", Base64.encodeToString(f.readBytes(), Base64.NO_WRAP))
            .put("send", true)
        val conn = URL(Daemon.note).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 3000
            conn.readTimeout = 30_000
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
            val code = conn.responseCode
            val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.use { it.readBytes() }?.decodeToString().orEmpty()
            val o = try { JSONObject(text) } catch (_: Throwable) { null }
            return if (code in 200..299 && o?.optBoolean("ok") == true) {
                val words = o.optString("text").trim()
                if (words.isEmpty()) "Nothing heard" else "Sent to your assistant: \"$words\""
            } else o?.optString("error")?.ifBlank { null } ?: "That did not send."
        } finally {
            conn.disconnect()
        }
    }

    /* Says one last thing on the card, then goes. */
    private fun close(text: String) {
        done = true
        label.text = text
        main.postDelayed({ finish() }, if (text.length > 40) 2200L else 1200L)
    }

    private fun buzz() {
        try {
            getSystemService(Vibrator::class.java)?.vibrate(VibrationEffect.createOneShot(30, VibrationEffect.DEFAULT_AMPLITUDE))
        } catch (_: Throwable) {
        }
    }

    @Deprecated("Back throws the note away.")
    override fun onBackPressed() {
        drop()
        done = true
        finish()
    }

    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        drop()
        unroute()
        io.shutdown()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "CCQuickNote"
        private const val MAX_MS = 60_000
        private const val WAIT_MS = 6_000L
        private const val QUIET_MS = 1_600L
        private const val SPEECH = 0.06f
    }
}
