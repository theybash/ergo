package dev.ergo.app

import android.app.ActivityManager
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.zip.GZIPOutputStream

/* Only fixed event names and numbers enter this file. Never pass exception messages or URLs. */
object Diagnosis {
    private val process = UUID.randomUUID().toString().replace("-", "")
    private val seq = AtomicLong()
    private val resume = AtomicLong()
    private val dropped = AtomicLong()
    private val worker = ThreadPoolExecutor(1, 1, 0L, TimeUnit.MILLISECONDS, ArrayBlockingQueue<Runnable>(64))
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var context: Context? = null
    private var lastUpload = 0L
    private val events = "process_start activity_create activity_start activity_resume activity_stop activity_destroy reload_native renderer_kill_planned renderer_recreate cover_timeout cover_show cover_hide page_loaded renderer_gone renderer_stall renderer_ready main_delay memory process_exit stream_attempt stream_up stream_down stream_digest stream_dispatch network_back call_ring call_answer call_start call_end page_ready call_pickup call_media_ready call_first_audio call_play_failed call_signal_ready page_start page_clock page_frame page_visible page_hidden page_hide page_show page_reload page_reload_hold page_navigation page_long_task page_frame_gap page_error page_request page_call upload_ok upload_failed budget_hold dropped ncall_ring_ready ncall_answer ncall_offer_sent ncall_answer_set ncall_connected ncall_first_speech ncall_hangup ncall_failed ncall_drop".split(" ").toSet()
    private val fields = "resume_id daemon_ms page_anchor_ms call_key attempt bridge_rtt_ms native_ms webview web_message_listener exit_at duration_ms away_ms status bytes plain_bytes ack_bytes reason pss_kb rss_kb free_mb low_memory page_ms origin_ms page_instance dns_ms connect_ms tls_ms response_ms dom_ms route stage count api build uptime_ms".split(" ").toSet()
    /* A call id is 12 hex digits from the daemon. As a number it pairs ring, Answer and end
       without carrying any text. Anything else gives 0, which means unknown. */
    fun callKey(id: String?): Long =
        id?.takeIf { it.matches(Regex("[a-f0-9]{12}")) }?.toLongOrNull(16) ?: 0L
    private fun submit(block: () -> Unit) {
        try { worker.execute { try { block() } catch (_: Throwable) { dropped.incrementAndGet() } } }
        catch (_: Throwable) { dropped.incrementAndGet() }
    }
    @Synchronized fun init(ctx: Context) {
        if (context != null) return
        context = ctx.applicationContext
        record("process_start", mapOf("api" to Build.VERSION.SDK_INT, "build" to BuildConfig.VERSION_CODE))
        submit {
            if (Build.VERSION.SDK_INT >= 30) {
                val prefs = ctx.getSharedPreferences("diagnosis", Context.MODE_PRIVATE)
                val last = prefs.getLong("exit", 0)
                val exits = ctx.getSystemService(ActivityManager::class.java).getHistoricalProcessExitReasons(null, 0, 8)
                exits.filter { it.timestamp > last }.forEach {
                    record("process_exit", mapOf("exit_at" to it.timestamp / 1000.0, "reason" to it.reason, "pss_kb" to it.pss, "rss_kb" to it.rss))
                }
                prefs.edit().putLong("exit", exits.maxOfOrNull { it.timestamp } ?: last).apply()
                if (exits.any { it.timestamp > last }) upload()
            }
        }
    }
    fun record(event: String, values: Map<String, Number> = emptyMap()) {
        if (event !in events || context == null) return
        val safe = JSONObject().put("resume_id", resume.get())
        values.forEach { (key, value) -> if (key != "resume_id" && key in fields && value.toDouble().isFinite() && value.toDouble() in 0.0..1.0e15) safe.put(key, value) }
        val row = JSONObject().put("seq", seq.incrementAndGet()).put("process", process)
            .put("at", System.currentTimeMillis() / 1000.0).put("elapsed_ms", SystemClock.elapsedRealtime())
            .put("event", event).put("fields", safe)
        submit { append(row) }
        if (event == "call_end") upload()
    }
    private fun folder(): File = File(context!!.noBackupFilesDir, "diagnosis").apply { mkdirs() }
    private fun append(row: JSONObject) {
        val dir = folder()
        val file = File(dir, "ring.jsonl")
        if (file.length() > 256 * 1024) {
            File(dir, "ring.7.jsonl").delete()
            for (i in 6 downTo 1) File(dir, "ring.$i.jsonl").renameTo(File(dir, "ring.${i + 1}.jsonl"))
            file.renameTo(File(dir, "ring.1.jsonl"))
        }
        file.appendText(row.toString() + "\n")
    }
    fun page(data: JSONObject) {
        val event = data.optString("event")
        if ((!event.startsWith("page_") && !event.startsWith("call_")) || event !in events) return
        val raw = data.optJSONObject("fields") ?: JSONObject()
        val safe = mutableMapOf<String, Number>()
        raw.keys().forEach { key -> (raw.opt(key) as? Number)?.let { safe[key] = it } }
        record(event, safe)
        if (event in setOf("page_frame", "page_navigation", "page_ready", "call_first_audio", "call_play_failed") || event in setOf("page_long_task", "page_frame_gap") && (safe["duration_ms"]?.toDouble() ?: 0.0) > 2000) upload(finished = true)
    }
    fun resumed() {
        val ctx = context ?: return
        resume.incrementAndGet()
        record("activity_resume")
        // Local queue measurement only. It makes no timed network call.
        Thread({
            val began = SystemClock.elapsedRealtime()
            main.post {
                val delay = SystemClock.elapsedRealtime() - began
                record("main_delay", mapOf("duration_ms" to delay, "uptime_ms" to SystemClock.uptimeMillis()))
                if (delay > 2000) upload()
            }
        }, "diagnosis-main-probe").start()
        submit {
            val info = ActivityManager.MemoryInfo()
            ctx.getSystemService(ActivityManager::class.java).getMemoryInfo(info)
            record("memory", mapOf("free_mb" to info.availMem / 1048576, "low_memory" to if (info.lowMemory) 1 else 0))
        }
        upload()
    }
    private fun validEvent(row: JSONObject): Boolean {
        if (row.keys().asSequence().toSet() != setOf("seq", "process", "at", "elapsed_ms", "event", "fields")) return false
        if (!row.optString("process").matches(Regex("[a-f0-9]{32}")) || row.optString("event") !in events) return false
        fun bounded(value: Any?): Boolean = value is Number && value.toDouble().isFinite() && value.toDouble() in 0.0..1.0e15
        if (listOf("seq", "at", "elapsed_ms").any { !bounded(row.opt(it)) } || row.optDouble("seq") % 1.0 != 0.0) return false
        val values = row.optJSONObject("fields") ?: return false
        return values.keys().asSequence().all { it in fields && bounded(values.opt(it)) }
    }
    private fun readPending(file: File): JSONObject? {
        if (!file.exists()) return null
        return try {
            val text = file.readText()
            require('\u0000' !in text)
            val body = JSONObject(text)
            require(body.keys().asSequence().toSet() == setOf("install", "batch", "events"))
            require(listOf("install", "batch").all { body.optString(it).matches(Regex("[a-f0-9]{32}")) })
            val rows = body.getJSONArray("events")
            require(rows.length() in 1..1000)
            require((0 until rows.length()).all { validEvent(rows.getJSONObject(it)) })
            body
        } catch (_: Exception) {
            file.delete()
            dropped.incrementAndGet()
            null
        }
    }
    fun upload(explicit: Boolean = false, finished: Boolean = false) {
        submit {
            val ctx = context ?: return@submit
            val now = SystemClock.elapsedRealtime()
            if (!explicit && !finished && now - lastUpload < 10_000) return@submit
            lastUpload = now
            val prefs = ctx.getSharedPreferences("diagnosis", Context.MODE_PRIVATE)
            val install = prefs.getString("install", null) ?: UUID.randomUUID().toString().replace("-", "").also { prefs.edit().putString("install", it).apply() }
            val pending = File(folder(), "pending.json")
            var body = readPending(pending)
            if (body == null) {
                val lines = (7 downTo 1).flatMap { File(folder(), "ring.$it.jsonl").takeIf { f -> f.exists() }?.readLines() ?: emptyList() } + (File(folder(), "ring.jsonl").takeIf { it.exists() }?.readLines() ?: emptyList())
                val selected = mutableListOf<JSONObject>()
                var size = 0
                for (line in lines.asReversed()) {
                    if (selected.size >= 500) break
                    val row = try {
                        require('\u0000' !in line)
                        JSONObject(line).also { require(validEvent(it)) }
                    } catch (_: Exception) {
                        dropped.incrementAndGet()
                        continue
                    }
                    if (size + line.length > 180_000) break
                    selected.add(row); size += line.length
                }
                if (selected.isEmpty()) return@submit
                val array = JSONArray()
                selected.asReversed().forEach { array.put(it) }
                body = JSONObject().put("install", install).put("batch", UUID.randomUUID().toString().replace("-", "")).put("events", array)
                pending.writeText(body.toString())
            }
            val plain = body.toString().toByteArray(Charsets.UTF_8)
            val buffer = ByteArrayOutputStream()
            GZIPOutputStream(buffer).use { it.write(plain) }
            val packed = buffer.toByteArray()
            if (plain.size > 262144 || packed.size > 65536) { pending.delete(); record("dropped", mapOf("count" to 1)); return@submit }
            val day = System.currentTimeMillis() / 86400000
            val used = if (prefs.getLong("day", 0) == day) prefs.getLong("bytes", 0) else 0
            if (!explicit && used + packed.size > 1048576) { record("budget_hold"); return@submit }
            // The destination comes only from the packaged build, never from a page or event.
            val origin = URL(Daemon.base)
            if (origin.userInfo != null || origin.query != null || origin.ref != null || origin.path !in listOf("", "/")) return@submit
            if (origin.protocol != "https" && !(BuildConfig.DEBUG && origin.host in listOf("10.0.2.2", "127.0.0.1"))) return@submit
            val connection = URL(origin, "/api/diagnosis/upload").openConnection() as HttpURLConnection
            try {
                connection.instanceFollowRedirects = false
                connection.connectTimeout = 10000; connection.readTimeout = 10000
                connection.requestMethod = "POST"; connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.setRequestProperty("Content-Encoding", "gzip")
                connection.setFixedLengthStreamingMode(packed.size)
                prefs.edit().putLong("day", day).putLong("bytes", used + packed.size).apply()
                connection.outputStream.use { it.write(packed) }
                val status = connection.responseCode
                if (status in 200..299) {
                    val ack = connection.inputStream.use { input ->
                        val out = ByteArrayOutputStream()
                        val chunk = ByteArray(512)
                        while (out.size() < 4096) {
                            val n = input.read(chunk, 0, minOf(chunk.size, 4096 - out.size()))
                            if (n < 0) break
                            out.write(chunk, 0, n)
                        }
                        out.toByteArray()
                    }
                    val result = JSONObject(String(ack, Charsets.UTF_8))
                    if (result.optBoolean("ok") && result.optString("batch") == body.optString("batch")) {
                        pending.delete()
                        record("upload_ok", mapOf("bytes" to packed.size, "plain_bytes" to plain.size, "ack_bytes" to ack.size, "count" to dropped.getAndSet(0)))
                    }
                } else record("upload_failed", mapOf("status" to status))
            } catch (_: Throwable) { record("upload_failed", mapOf("status" to 0)) }
            finally { connection.disconnect() }
        }
    }
}
