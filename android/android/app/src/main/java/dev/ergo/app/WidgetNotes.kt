package dev.ergo.app

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.MediaRecorder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.Executors

internal data class WidgetNote(val id: String, val agent: String, val job: Int, val stage: String,
    val started: Long, val length: Long = 0, val caption: String = "", val undoUntil: Long = 0, val error: String = "") {
    fun folder(c: Context) = File(c.filesDir, "widget-notes/" + id)
    fun audio(c: Context) = File(folder(c), "voice.m4a")
    fun json() = JSONObject().put("id", id).put("agent", agent).put("job", job).put("stage", stage)
        .put("started", started).put("length", length).put("caption", caption).put("undo", undoUntil).put("error", error).toString()
}

internal object WidgetNotes {
    private const val UNDO_MS = 7000L
    private val main = Handler(Looper.getMainLooper())
    private fun prefs(c: Context) = c.getSharedPreferences("widget.recordings", Context.MODE_PRIVATE)
    private fun decode(raw: String): WidgetNote {
        val n = JSONObject(raw)
        return WidgetNote(n.getString("id"), n.getString("agent"), n.getInt("job"), n.getString("stage"),
            n.getLong("started"), n.optLong("length"), n.optString("caption"), n.optLong("undo"), n.optString("error"))
    }
    fun get(c: Context, id: String): WidgetNote? = prefs(c).getString(id, null)?.let(::decode)
    private fun notes(c: Context) = prefs(c).all.values.filterIsInstance<String>().map(::decode)
    fun current(c: Context): WidgetNote? = notes(c).filter { it.stage in setOf("recording", "caption") }
        .maxWithOrNull(compareBy({ it.stage == "recording" }, { it.job }))
    fun pickerFeedback(c: Context): WidgetNote? {
        val now = System.currentTimeMillis()
        return notes(c).filter { it.stage == "failed" || (it.stage == "queued" && it.undoUntil > now) }
            .maxWithOrNull(compareBy({ it.stage == "queued" }, { it.undoUntil }, { it.job }))
    }
    private fun put(c: Context, n: WidgetNote) {
        check(prefs(c).edit().putString(n.id, n.json()).commit()) { "Could not save the recording details." }
    }

    @Synchronized fun begin(c: Context, agent: String): WidgetNote {
        check(current(c) == null) { "Finish the previous recording first." }
        val number = prefs(c).getInt("nextJob", 72900)
        val n = WidgetNote(UUID.randomUUID().toString().replace("-", ""), agent, number, "recording", SystemClock.elapsedRealtime())
        check(n.folder(c).mkdirs())
        check(prefs(c).edit().putInt("nextJob", number + 1).putString(n.id, n.json()).commit())
        return n
    }

    @Synchronized fun stopped(c: Context, id: String, length: Long, error: String = "") {
        val n = get(c, id) ?: return
        if (n.stage == "recording") put(c, n.copy(stage = if (error.isEmpty()) "caption" else "failed", length = length, error = error))
    }

    @Synchronized fun caption(c: Context, id: String, text: String) {
        val n = get(c, id) ?: return
        if (n.stage == "caption" || n.stage == "failed") put(c, n.copy(caption = text))
    }

    @Synchronized fun send(c: Context, id: String, text: String) {
        val n = get(c, id) ?: return
        if (n.stage != "caption" && n.stage != "failed") return
        val queued = n.copy(stage = "queued", caption = text.trim(), error = "", undoUntil = System.currentTimeMillis() + UNDO_MS)
        put(c, queued)
        schedule(c, queued)
        val app = c.applicationContext
        main.postDelayed({ ErgoWidget.redraw(app); WidgetDeliveryJob.retry(app, id) }, UNDO_MS + 50)
        ErgoWidget.redraw(c)
    }

    fun schedule(c: Context, n: WidgetNote) {
        val scheduler = c.getSystemService(JobScheduler::class.java)
        val extras = android.os.PersistableBundle().apply { putString("note", n.id) }
        val job = JobInfo.Builder(n.job, ComponentName(c, WidgetDeliveryJob::class.java))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).setExtras(extras)
            .setMinimumLatency((n.undoUntil - System.currentTimeMillis()).coerceAtLeast(0))
            .setBackoffCriteria(30000, JobInfo.BACKOFF_POLICY_EXPONENTIAL).build()
        scheduler.schedule(job)
    }

    @Synchronized fun undo(c: Context, id: String): Boolean {
        val n = get(c, id) ?: return false
        if (n.stage != "queued" || System.currentTimeMillis() >= n.undoUntil) return false
        put(c, n.copy(stage = "caption", undoUntil = 0))
        c.getSystemService(JobScheduler::class.java).cancel(n.job)
        ErgoWidget.redraw(c)
        return true
    }

    @Synchronized fun failed(c: Context, id: String, message: String) {
        val n = get(c, id) ?: return
        put(c, n.copy(stage = "failed", error = message))
    }

    @Synchronized fun remove(c: Context, id: String) {
        val n = get(c, id) ?: return
        if (prefs(c).edit().remove(n.id).commit()) n.folder(c).deleteRecursively()
    }

    @Synchronized fun recover(c: Context) {
        val n = current(c)
        if (n?.stage == "recording" && n.id != WidgetRecorder.runningId) {
            val readable = runCatching {
                val meta = android.media.MediaMetadataRetriever()
                try {
                    meta.setDataSource(n.audio(c).path)
                    meta.extractMetadata(android.media.MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLong()
                } finally { meta.release() }
            }.getOrNull()
            stopped(c, n.id, readable ?: 0, if (readable != null) "" else "Android interrupted this recording before it closed.")
        }
        val jobs = c.getSystemService(JobScheduler::class.java)
        for (pending in notes(c).filter { it.stage == "queued" }) if (jobs.getPendingJob(pending.job) == null) schedule(c, pending)
    }
}

class WidgetRecorder : Service() {
    private var clock: WidgetClock? = null
    private var recorder: MediaRecorder? = null
    private var note: WidgetNote? = null
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "stop") {
            if (note?.id == intent.getStringExtra("note")) finishNote()
            return START_NOT_STICKY
        }
        val agent = intent?.getStringExtra("agent") ?: return START_NOT_STICKY
        if (recorder != null) return START_NOT_STICKY
        try {
            WidgetNotes.recover(this)
            val n = WidgetNotes.begin(this, agent)
            note = n
            runningId = n.id
            val label = WidgetData.agent(this, agent).name
            val channel = "widget_recorder"
            getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(channel, "Voice recorder", NotificationManager.IMPORTANCE_LOW))
            val stop = PendingIntent.getActivity(this, 0, sheetIntent(this, "stop", n.id), PendingIntent.FLAG_IMMUTABLE)
            val notice = NotificationCompat.Builder(this, channel).setSmallIcon(R.drawable.ic_mic)
                .setContentTitle("Recording for " + label).setContentText("Stop and add a caption")
                .setContentIntent(stop).addAction(0, "Stop", stop).setOngoing(true).setUsesChronometer(true).build()
            if (Build.VERSION.SDK_INT >= 29) startForeground(71802, notice, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            else startForeground(71802, notice)
            recorder = VoiceNote.recorder(this, n.audio(this), widget = true).also { r ->
                r.setMaxDuration(60 * 60 * 1000)
                r.setOnInfoListener { _, what, _ -> if (what == MediaRecorder.MEDIA_RECORDER_INFO_MAX_DURATION_REACHED) finishNote() }
                r.setOnErrorListener { _, _, _ -> finishNote() }
            }
            recorder!!.prepare()
            recorder!!.start()
            changed()
            clock = WidgetClock(this, n.started, WidgetArt.foreground(this, WidgetData.agent(this, agent))).also { it.start() }
        } catch (e: Exception) {
            note?.let { WidgetNotes.remove(this, it.id) }
            recorder?.release(); recorder = null; note = null; runningId = ""
            widgetToast("Could not start the microphone. Check microphone access and available storage.")
            changed()
            stopSelf()
        }
        return START_NOT_STICKY
    }

    private fun finishNote() {
        val n = note ?: return
        note = null
        clock?.stop(); clock = null
        val length = SystemClock.elapsedRealtime() - n.started
        val good = runCatching { recorder?.stop(); n.audio(this).length() >= 1000 }.getOrDefault(false)
        recorder?.release(); recorder = null; runningId = ""
        WidgetNotes.stopped(this, n.id, length, if (good) "" else "This recording was too short or the microphone stopped.")
        changed()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }
    private fun changed() {
        sendBroadcast(Intent(CHANGED).setPackage(packageName))
        ErgoWidget.redraw(this)
    }
    override fun onDestroy() { finishNote(); super.onDestroy() }
    companion object {
        const val CHANGED = "dev.ergo.app.WIDGET_RECORDING_CHANGED"
        @Volatile var runningId = ""
            private set
    }
}

class WidgetDeliveryJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        val id = params.extras.getString("note") ?: return false
        worker.execute { jobFinished(params, !deliver(this, id)) }
        return true
    }
    override fun onStopJob(params: JobParameters) = true
    companion object {
        private val worker = Executors.newSingleThreadExecutor()
        fun retry(c: Context, id: String) { worker.execute { deliver(c, id) } }
        private fun deliver(c: Context, id: String): Boolean {
            val n = WidgetNotes.get(c, id) ?: return true
            if (n.stage != "queued") return true
            if (System.currentTimeMillis() < n.undoUntil) return false
            try {
                val parts = WidgetAudio.parts(c, n)
                val meta = JSONObject().put("agent", n.agent).put("mime", "audio/mp4").put("note_id", id).put("caption", n.caption)
                val ack = VoiceNote.upload(meta, parts, multiple = true)
                if (ack.optString("note_id") != id || ack.optString("agent") != n.agent) throw IOException("Missing delivery receipt")
                WidgetNotes.remove(c, id)
            } catch (e: WidgetHttpError) {
                if (e.status >= 500 || e.status == 429) return false
                WidgetNotes.failed(c, id, e.message ?: "Check this recording before sending again.")
            } catch (_: IOException) { return false }
            catch (_: Exception) { WidgetNotes.failed(c, id, "The phone could not read the saved audio.") }
            ErgoWidget.redraw(c)
            return true
        }
    }
}
