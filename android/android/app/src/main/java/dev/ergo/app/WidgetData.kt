package dev.ergo.app

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

internal fun JSONArray.objects() = (0 until length()).mapNotNull { optJSONObject(it) }
internal fun Context.widgetPrefs() = getSharedPreferences("ergo.widgets", Context.MODE_PRIVATE)
internal fun Context.widgetToast(message: String) {
    Handler(Looper.getMainLooper()).post { Toast.makeText(applicationContext, message, Toast.LENGTH_LONG).show() }
}

internal class WidgetHttpError(val status: Int, message: String) : IOException(message)

internal object WidgetData {
    val io = Executors.newSingleThreadExecutor()
    private val refreshPending = AtomicBoolean()
    private val artWorker = Executors.newSingleThreadExecutor()
    private val artPending = AtomicBoolean()
    private const val SYNC_JOB = 71801
    private val open = setOf("offered", "waiting_remind", "talking")

    fun request(path: String, body: JSONObject? = null): JSONObject {
        val conn = URL(Daemon.base + path).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 4000
            conn.readTimeout = 12000
            if (body != null) {
                conn.requestMethod = "POST"
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                val bytes = body.toString().toByteArray()
                conn.setFixedLengthStreamingMode(bytes.size)
                conn.outputStream.use { it.write(bytes) }
            }
            if (conn.responseCode !in 200..299) {
                val error = conn.errorStream?.bufferedReader()?.use { it.readText() }.orEmpty()
                val message = runCatching { JSONObject(error).getString("error") }.getOrNull()
                throw WidgetHttpError(conn.responseCode, message ?: "Ergo could not complete the request.")
            }
            return conn.inputStream.bufferedReader().use { JSONObject(it.readText()) }
        } finally { conn.disconnect() }
    }

    private fun stored(c: Context, key: String) = JSONArray(c.widgetPrefs().getString(key, "[]"))
    private fun queue(c: Context) = stored(c, "actions").objects()
    fun agents(c: Context): List<WidgetAgent> {
        val known = stored(c, "agents").objects().map { WidgetAgent(it.getString("id"), it.getString("name")) }
        return known.distinctBy { it.id }
    }
    fun agent(c: Context, id: String, name: String = "") = agents(c).firstOrNull { it.id == id }
        ?: WidgetAgent(id, name.ifBlank { id })

    fun recent(c: Context, action: String): JSONObject? {
        val p = c.widgetPrefs()
        if (p.getLong(action + "Until", 0) <= System.currentTimeMillis()) return null
        return p.getString("recent_" + action, null)?.let(::JSONObject)
    }
    private fun showResult(c: Context, action: String, card: JSONObject) {
        val delay = 2600L
        c.widgetPrefs().edit().putString("recent_" + action, card.toString())
            .putLong(action + "Until", System.currentTimeMillis() + delay).apply()
        Handler(Looper.getMainLooper()).postDelayed({ ErgoWidget.redraw(c) }, delay + 60)
    }

    fun cards(c: Context): List<JSONObject> {
        val ops = queue(c)
        val hidden = ops.map { it.optString("target") }.toSet()
        val saved = stored(c, "cards").objects().filterNot { it.getString("id") in hidden }
        val added = ops.filter { it.getString("op") == "add" }.map {
            JSONObject().put("id", "local-" + it.getString("id")).put("state", "mine").put("agent", "owner")
                .put("by", "owner").put("title", it.getJSONObject("body").getString("title"))
                .put("due", it.getJSONObject("body").optLong("due"))
        }
        val ticked = recent(c, "tick")
        if (ticked != null) {
            ticked.put("state", ticked.optString("kind", "mine")).put("checked", true)
            return saved.filterNot { it.optString("id") == ticked.optString("id") } + added + ticked
        }
        return saved + added
    }
    fun offers(c: Context) = cards(c).filter { it.optString("agent") != "owner" && it.optString("state") in open }
        .sortedByDescending { it.optLong("created") }

    private fun cacheCards(c: Context, cards: JSONArray) {
        val fields = listOf("id", "state", "agent", "agent_name", "by", "owner", "owner_name", "title", "due", "created", "proactive", "prep_file")
        val kept = cards.objects().filter { it.optString("state") in open || it.optString("state") in setOf("mine","owed") }
            .map { card -> JSONObject().apply {
                for (key in fields) if (!card.isNull(key)) put(key, card.get(key))
                put("prepared", card.optBoolean("proactive") && (card.optBoolean("prepared") || card.optString("prep").isNotBlank() || card.optString("prep_file").isNotBlank()))
            } }
        c.widgetPrefs().edit().putString("cards", JSONArray(kept).toString()).putBoolean("loaded", true).apply()
    }

    fun refresh(context: Context) {
        val c = context.applicationContext
        if (!ErgoWidget.installed(c) || !refreshPending.compareAndSet(false, true)) return
        io.execute {
            refreshPending.set(false)
            load(c)
        }
    }

    private fun load(c: Context) {
        runCatching { cacheCards(c, request("/api/tasks").getJSONArray("tasks")) }
        val p = c.widgetPrefs()
        if (System.currentTimeMillis() - p.getLong("rosterAt", 0) > 15 * 60000) runCatching {
            val roster = request("/api/assist/agents").getJSONArray("agents").objects().map {
                JSONObject().put("id", it.getString("id")).put("name", it.getString("name"))
            }
            p.edit().putString("agents", JSONArray(roster).toString()).putLong("rosterAt", System.currentTimeMillis()).apply()
            if (artPending.compareAndSet(false, true)) artWorker.execute {
                try { for (a in agents(c)) runCatching { WidgetArt.cacheFace(c, a) } }
                finally { artPending.set(false); ErgoWidget.redraw(c) }
            }
        }
        ErgoWidget.redraw(c)
    }

    fun act(c: Context, op: String, target: String = "", body: JSONObject = JSONObject()) {
        val ctx = c.applicationContext
        io.execute {
            val ops = queue(ctx)
            if (target.isNotEmpty() && ops.any { it.optString("target") == target }) return@execute
            if (op == "add" && ops.any { it.optJSONObject("body")?.optString("title") == body.optString("title") }) return@execute
            if (op == "add") body.put("client_id", UUID.randomUUID().toString().replace("-", ""))
            val item = JSONObject().put("op", op).put("target", target).put("body", body).put("id", UUID.randomUUID().toString())
            if (!ctx.widgetPrefs().edit().putString("actions", JSONArray(ops + item).toString()).commit()) {
                ctx.widgetToast("Could not save the action on this phone."); return@execute
            }
            schedule(ctx)
            ErgoWidget.redraw(ctx)
            if (!drain(ctx)) ctx.widgetToast("Saved on this phone. Ergo will sync when it can connect.")
        }
    }

    fun schedule(c: Context) {
        val jobs = c.getSystemService(JobScheduler::class.java)
        if (jobs.getPendingJob(SYNC_JOB) == null) jobs.schedule(JobInfo.Builder(SYNC_JOB, ComponentName(c, WidgetSyncJob::class.java))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build())
    }

    // All cache writes and actions share one executor, so a late read cannot resurrect a ticked row.
    fun drain(c: Context): Boolean {
        val ops = queue(c).toMutableList()
        while (ops.isNotEmpty()) {
            val item = ops.first()
            val op = item.getString("op")
            val id = item.getString("target")
            val path = if (op == "add") "/api/tasks/mine" else "/api/tasks/" + Uri.encode(id) + "/" + op
            try {
                val response = request(path, item.getJSONObject("body"))
                if (response.optBoolean("busy")) {
                    c.widgetPrefs().edit().putString("busyOffer", id).apply()
                } else if (response.has("id")) {
                    if (op == "tick" || (op == "yes" && response.optString("state") == "yes")) showResult(c, op, response)
                    val cards = stored(c, "cards").objects().filterNot { it.getString("id") == response.getString("id") }
                    cacheCards(c, JSONArray(cards + response))
                    if (id == c.widgetPrefs().getString("busyOffer", "")) c.widgetPrefs().edit().remove("busyOffer").apply()
                }
            } catch (e: WidgetHttpError) {
                if (e.status >= 500 || e.status == 429) return false
                c.widgetToast(e.message ?: "Ergo could not apply the action.")
            } catch (_: IOException) { return false }
            ops.removeAt(0)
            c.widgetPrefs().edit().putString("actions", JSONArray(ops).toString()).commit()
            ErgoWidget.redraw(c)
        }
        load(c)
        return true
    }
}

class WidgetSyncJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        WidgetData.io.execute { jobFinished(params, !WidgetData.drain(this)) }
        return true
    }
    override fun onStopJob(params: JobParameters) = true
}
