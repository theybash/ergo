package dev.ergo.app

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import androidx.core.content.ContextCompat
import org.json.JSONObject
import org.webrtc.AudioSource
import org.webrtc.AudioTrack
import org.webrtc.DataChannel
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStream
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import org.webrtc.audio.AudioDeviceModule
import org.webrtc.audio.JavaAudioDeviceModule
import java.net.HttpURLConnection
import java.net.URL
import java.nio.ByteBuffer
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/* A spike: an agent's call run natively, with no WebView. Off unless the "native_call" switch is
   on (setEnabled, or CCNativePlugin.setNativeCall). With it off, nothing here runs.

   The web call (web-react/src/shell/voiceSession.js) waits for the page to load before it even
   asks the daemon's door. Here the work is done while the phone rings:

     ring    the door (POST /api/voice/session), the peer connection, the data channel, the offer
             and its routes. The microphone stays closed: WebRTC opens it only once the answer is
             set and the call connects.
     Answer  the offer (POST /api/voice/offer), which is the only step left. The daemon asks
             OpenAI for its answer, and the audio starts as soon as the answer is set.

   The data channel's events are written to the log under CCNative, so we can see what the web
   handles that this does not. Tool calls go through the daemon's one tool door, as the web's do.
   The audio plays through WebRTC's own audio device, on the call's audio path. */
object NativeCall {

    private const val TAG = "CCNative"
    private const val PREFS = "desk_calls"
    private const val KEY = "native_call"
    private const val CHANNEL = "oai-events"
    // The web's numbers: the offer goes 800 ms after the first route, or at 10 s at most.
    private const val ICE_EARLY_MS = 800L
    private const val ICE_WAIT_MS = 10_000L
    // A prepared call nobody answers is dropped after this.
    private const val PREPARED_MS = 60_000L
    private const val CLOSE_WAIT_MS = 3_000L
    private const val ENDING_QUIET_MS = 3_000L
    private const val ENDING_CAP_MS = 10_000L

    /* Phone diagnosis stage codes for ncall_failed (docs/diagnosis.md). Numbers only: an
       exception message never goes into the record. */
    private const val STAGE_DOOR = 1
    private const val STAGE_PEER = 2
    private const val STAGE_OFFER = 3
    private const val STAGE_SEND = 4
    private const val STAGE_REMOTE = 5
    private const val STAGE_ICE = 6
    private const val STAGE_CHANNEL = 7
    private const val STAGE_NOTHING = 8
    /* Hang up reasons for ncall_hangup: 0 his tap or the agent's end_call, 1 failed, 2 the data
       channel closed, 3 anything else. */
    private fun reasonCode(why: String) = when (why) { "hangup" -> 0; "failed" -> 1; "closed" -> 2; else -> 3 }
    private fun key() = Diagnosis.callKey(callId)
    @Volatile private var answeredAt = 0L
    @Volatile private var spoke = false

    enum class State { IDLE, PREPARING, READY, CONNECTING, LIVE, ENDED }

    @Volatile var state = State.IDLE
        private set
    @Volatile var who = ""
    @Volatile var agent = ""
    @Volatile var speaker = false
        private set
    @Volatile var muted = false
        private set
    /* When the audio connected, on the elapsed clock, or 0. */
    @Volatile var since = 0L
        private set
    @Volatile var problem = ""
        private set
    val live get() = state == State.CONNECTING || state == State.LIVE

    private val main = Handler(Looper.getMainLooper())
    // Every peer connection step runs on this one thread, in order. Tool calls have their own.
    private val io = Executors.newSingleThreadExecutor { Thread(it, "cc-native-call") }
    private val tools = Executors.newCachedThreadPool { Thread(it, "cc-native-tool") }
    private val listeners = CopyOnWriteArraySet<() -> Unit>()

    private var initialized = false
    private var factory: PeerConnectionFactory? = null
    private var adm: AudioDeviceModule? = null
    private var pc: PeerConnection? = null
    private var dc: DataChannel? = null
    private var source: AudioSource? = null
    private var track: AudioTrack? = null

    @Volatile private var callId = ""
    @Volatile private var sessionId = ""
    @Volatile private var offer = ""
    @Volatile private var preparedAt = 0L
    @Volatile private var charged = 0.0
    @Volatile private var closed: CountDownLatch? = null
    private var timing = JSONObject()
    private var oldMode = AudioManager.MODE_NORMAL
    // The event types seen on this call, for the summary at the end.
    private val seen = sortedSetOf<String>()

    fun enabled(ctx: Context) =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY, BuildConfig.NATIVE_CALL)

    fun setEnabled(ctx: Context, on: Boolean) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY, on).apply()
    }

    fun listen(fn: () -> Unit) { listeners.add(fn) }
    fun unlisten(fn: () -> Unit) { listeners.remove(fn) }
    private fun changed() = main.post { listeners.forEach { it() } }

    private fun set(next: State) {
        state = next
        changed()
    }

    // -- the ring --------------------------------------------------------------------------

    /* The ring is up: everything but the offer itself is done now. A ring with no call id is
       not an agent's call, and is left to the web. */
    fun prepare(ctx: Context, r: JSONObject) {
        if (!enabled(ctx)) return
        val id = r.optString("call")
        if (id.isBlank()) return
        if (live) return
        if (id == callId && (state == State.PREPARING || state == State.READY)) return
        val app = ctx.applicationContext
        Diagnosis.init(app)
        callId = id
        agent = r.optString("agent")
        who = r.optString("agent").ifBlank { "Ergo" }.replace('-', ' ').replaceFirstChar { it.uppercase() }
        preparedAt = SystemClock.elapsedRealtime()
        problem = ""
        set(State.PREPARING)
        io.execute { build(app, id) }
        // Not answered in time: let it all go.
        main.postDelayed({
            if ((state == State.PREPARING || state == State.READY) && callId == id &&
                SystemClock.elapsedRealtime() - preparedAt >= PREPARED_MS) drop()
        }, PREPARED_MS)
    }

    /* Declined, missed, or Prompt: a prepared call goes, and nothing was answered. */
    fun drop() {
        if (state != State.PREPARING && state != State.READY) return
        Log.i(TAG, "prepared call dropped")
        Diagnosis.record("ncall_drop", mapOf("call_key" to key()))
        io.execute { dispose() }
        set(State.IDLE)
    }

    /* Whether Answer on the ring should take the native path: the switch is on, the ring was
       prepared for this call, and the microphone is allowed. */
    fun canAnswer(ctx: Context): Boolean {
        val mic = ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        return enabled(ctx) && mic && callId.isNotBlank() &&
            (state == State.PREPARING || state == State.READY)
    }

    /* Answer: the offer goes, and the call screen opens. Works over the lock screen, so there is
       no unlock to wait for. Returns false when the web should take the call instead. */
    fun answer(ctx: Context): Boolean {
        if (!canAnswer(ctx)) return false
        val app = ctx.applicationContext
        val t0 = SystemClock.elapsedRealtime()
        answeredAt = t0
        spoke = false
        Diagnosis.record("ncall_answer", mapOf("call_key" to key(), "stage" to if (state == State.READY) 1 else 0))
        set(State.CONNECTING)
        // The phone into call audio, the call registered as answered, the service with the
        // microphone type, and the notification naming who is on the line.
        val am = app.getSystemService(AudioManager::class.java)
        oldMode = am.mode
        am.mode = AudioManager.MODE_IN_COMMUNICATION
        CommandService.callName(who)
        CommandService.callStarted(app)
        app.startActivity(Intent(app, NativeCallScreen::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        io.execute { connect(app, t0) }
        return true
    }

    /* The tap on the ring answered with nothing prepared (the system answered, a headset): the
       last ring is prepared and answered at once. */
    fun answerLastRing(ctx: Context): Boolean {
        val r = DeskCall.lastRing ?: return false
        prepare(ctx, r)
        return answer(ctx)
    }

    // -- the call --------------------------------------------------------------------------

    /* The loudspeaker, or back to the earpiece, through the same route the web call uses. */
    fun setSpeaker(ctx: Context, next: Boolean) {
        speaker = next
        CallAudio.setSpeaker(ctx, next, now = true)
        changed()
    }

    fun setMuted(next: Boolean) {
        muted = next
        try { track?.setEnabled(!next) } catch (_: Throwable) {}
        send(JSONObject().put("type", if (next) "session.input_audio.mute" else "session.input_audio.unmute"))
        CommandService.callState(next, false)
        changed()
    }

    /* Hang up: the goodbye to OpenAI, the wait for the billed seconds, the seconds to the daemon
       by the same route the web uses (POST /api/voice/end), and everything let go. */
    fun hangUp(ctx: Context, why: String = "hangup") {
        if (!live) { drop(); return }
        val app = ctx.applicationContext
        val wall = if (since > 0) (SystemClock.elapsedRealtime() - since) / 1000.0 else 0.0
        val sid = sessionId
        Diagnosis.record("ncall_hangup", mapOf("call_key" to key(), "reason" to reasonCode(why),
            "duration_ms" to if (since > 0) SystemClock.elapsedRealtime() - since else 0L))
        // Lines still inside their turn gap are finished now, so the record has them.
        main.removeCallbacks(hisDone); main.removeCallbacks(hersDone)
        his.toString().trim().takeIf { WORD.containsMatchIn(it) }?.let { keep("you", it) }; his.setLength(0)
        hers.toString().trim().takeIf { WORD.containsMatchIn(it) }?.let { keep("voice", it) }; hers.setLength(0)
        set(State.ENDED)
        main.removeCallbacksAndMessages(null)
        ending = false
        val latch = CountDownLatch(1)
        closed = latch
        send(JSONObject().put("type", "session.close"))
        CommandService.callEnded(app)
        if (speaker) { speaker = false; CallAudio.setSpeaker(app, false, now = true) }
        try { app.getSystemService(AudioManager::class.java).mode = oldMode } catch (_: Throwable) {}
        io.execute {
            try { latch.await(CLOSE_WAIT_MS, TimeUnit.MILLISECONDS) } catch (_: InterruptedException) {}
            val seconds = if (charged > 0) charged else wall
            if (sid.isNotBlank()) {
                try {
                    post("/api/voice/end", JSONObject().put("session_id", sid).put("seconds", seconds).put("why", why))
                } catch (e: Throwable) {
                    Log.i(TAG, "the end did not reach the daemon: $e")
                }
            }
            Log.i(TAG, "call ended ($why), $seconds s, events seen: ${seen.joinToString(", ")}")
            dispose()
            main.post { if (state == State.ENDED) set(State.IDLE) }
        }
    }

    // -- the work, on the io thread ------------------------------------------------------------

    private fun build(app: Context, id: String) {
        val t0 = SystemClock.elapsedRealtime()
        timing = JSONObject()
        var stage = STAGE_DOOR
        try {
            // The door, as the web asks it. It answers nothing and costs nothing.
            val door = post("/api/voice/session", JSONObject().put("caller", id))
            timing.put("door_ms", SystemClock.elapsedRealtime() - t0)
            door.optJSONObject("caller")?.optString("name")?.takeIf { it.isNotBlank() }?.let { who = it; changed() }
            door.optLong("turn_gap_ms", 0L).takeIf { it > 0 }?.let { gapMs = it }
            if (callId != id || state != State.PREPARING && state != State.CONNECTING) return

            stage = STAGE_PEER
            if (!initialized) {
                PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(app)
                    .createInitializationOptions())
                initialized = true
            }
            val a = JavaAudioDeviceModule.builder(app)
                .setUseHardwareAcousticEchoCanceler(true)
                .setUseHardwareNoiseSuppressor(true)
                .createAudioDeviceModule()
            adm = a
            val f = PeerConnectionFactory.builder().setAudioDeviceModule(a).createPeerConnectionFactory()
            factory = f
            // The web's new RTCPeerConnection() has no STUN server either. OpenAI's end is public,
            // so the phone's own routes are enough.
            val config = PeerConnection.RTCConfiguration(emptyList()).apply {
                sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
            }
            val gathered = CountDownLatch(1)
            var routes = 0
            val conn = f.createPeerConnection(config, object : PeerConnection.Observer {
                override fun onSignalingChange(s: PeerConnection.SignalingState?) {}
                override fun onIceConnectionChange(s: PeerConnection.IceConnectionState?) {
                    Log.i(TAG, "ice $s")
                    if (s == PeerConnection.IceConnectionState.CONNECTED && state == State.CONNECTING) {
                        since = SystemClock.elapsedRealtime()
                        Diagnosis.record("ncall_connected", mapOf("call_key" to key(), "duration_ms" to since - answeredAt))
                        set(State.LIVE)
                        main.postDelayed(watchSilence, SILENCE_TICK_MS)
                    }
                    if (s == PeerConnection.IceConnectionState.FAILED && live) {
                        Diagnosis.record("ncall_failed", mapOf("call_key" to key(), "stage" to STAGE_ICE))
                        problem = "The connection failed."
                        main.post { hangUp(app, "failed") }
                    }
                }
                override fun onIceConnectionReceivingChange(b: Boolean) {}
                override fun onIceGatheringChange(s: PeerConnection.IceGatheringState?) {
                    if (s == PeerConnection.IceGatheringState.COMPLETE) gathered.countDown()
                }
                override fun onIceCandidate(c: IceCandidate?) {
                    routes++
                    if (routes == 1) main.postDelayed({ gathered.countDown() }, ICE_EARLY_MS)
                    if (c?.sdp?.contains(" typ srflx ") == true) gathered.countDown()
                }
                override fun onIceCandidatesRemoved(c: Array<out IceCandidate>?) {}
                override fun onAddStream(s: MediaStream?) {}
                override fun onRemoveStream(s: MediaStream?) {}
                override fun onDataChannel(d: DataChannel?) {}
                override fun onRenegotiationNeeded() {}
            }) ?: throw IllegalStateException("no peer connection")
            pc = conn
            // The microphone as a track. WebRTC starts recording only once the call connects.
            val src = f.createAudioSource(MediaConstraints())
            source = src
            val t = f.createAudioTrack("mic", src)
            t.setEnabled(!muted)
            track = t
            conn.addTrack(t, listOf("mic"))
            // Before the offer, or the channel is not in it.
            val d = conn.createDataChannel(CHANNEL, DataChannel.Init()) ?: throw IllegalStateException("no data channel")
            dc = d
            d.registerObserver(object : DataChannel.Observer {
                override fun onBufferedAmountChange(n: Long) {}
                override fun onStateChange() {
                    Log.i(TAG, "data channel ${d.state()}")
                    if (d.state() == DataChannel.State.CLOSED && live) {
                        Diagnosis.record("ncall_failed", mapOf("call_key" to key(), "stage" to STAGE_CHANNEL))
                        main.post { hangUp(app, "closed") }
                    }
                }
                override fun onMessage(b: DataChannel.Buffer) {
                    val bytes = ByteArray(b.data.remaining())
                    b.data.get(bytes)
                    onEvent(app, String(bytes, Charsets.UTF_8))
                }
            })
            stage = STAGE_OFFER
            val desc = await { o -> conn.createOffer(o, MediaConstraints()) }
            await { o -> conn.setLocalDescription(o, desc) }
            val g0 = SystemClock.elapsedRealtime()
            gathered.await(ICE_WAIT_MS, TimeUnit.MILLISECONDS)
            timing.put("gather_ms", SystemClock.elapsedRealtime() - g0)
            offer = conn.localDescription?.description ?: throw IllegalStateException("no offer")
            if (routes == 0) throw IllegalStateException("no network route")
            Log.i(TAG, "prepared in ${SystemClock.elapsedRealtime() - t0} ms, $routes routes")
            Diagnosis.record("ncall_ring_ready", mapOf("call_key" to Diagnosis.callKey(id),
                "duration_ms" to SystemClock.elapsedRealtime() - t0, "count" to routes))
            if (state == State.PREPARING) set(State.READY)
        } catch (e: Throwable) {
            Log.i(TAG, "prepare failed: $e")
            Diagnosis.record("ncall_failed", mapOf("call_key" to Diagnosis.callKey(id), "stage" to stage))
            problem = e.message ?: e.toString()
            if (state == State.PREPARING) { dispose(); set(State.IDLE) }
            else if (live) main.post { hangUp(app, "failed") }
        }
    }

    private fun connect(app: Context, t0: Long) {
        val conn = pc
        if (conn == null || offer.isBlank() || state != State.CONNECTING) {
            Log.i(TAG, "nothing prepared to answer with: $problem")
            Diagnosis.record("ncall_failed", mapOf("call_key" to key(), "stage" to STAGE_NOTHING))
            main.post { hangUp(app, "failed") }
            return
        }
        var stage = STAGE_SEND
        try {
            timing.put("before_offer_ms", SystemClock.elapsedRealtime() - t0)
            Diagnosis.record("ncall_offer_sent", mapOf("call_key" to key(), "duration_ms" to SystemClock.elapsedRealtime() - t0))
            val body = JSONObject().put("sdp", offer).put("view", "all").put("caller", callId).put("timing", timing)
            val got = post("/api/voice/offer", body)
            sessionId = got.optString("session_id")
            got.optLong("silence_minutes", 0L).takeIf { it > 0 }?.let { silenceMs = it * 60_000L }
            val sdp = got.optString("sdp")
            if (sdp.isBlank()) throw IllegalStateException("the daemon sent no answer")
            stage = STAGE_REMOTE
            await { o -> conn.setRemoteDescription(o, SessionDescription(SessionDescription.Type.ANSWER, sdp)) }
            Log.i(TAG, "answer set ${SystemClock.elapsedRealtime() - t0} ms after the tap, session $sessionId")
            Diagnosis.record("ncall_answer_set", mapOf("call_key" to key(), "duration_ms" to SystemClock.elapsedRealtime() - t0))
            if (state != State.CONNECTING && state != State.LIVE) {
                // Hung up while OpenAI was opening it: the daemon still hears it ended.
                post("/api/voice/end", JSONObject().put("session_id", sessionId).put("seconds", 0).put("why", "hangup"))
                dispose()
            }
        } catch (e: Throwable) {
            Log.i(TAG, "the offer failed: $e")
            Diagnosis.record("ncall_failed", mapOf("call_key" to key(), "stage" to stage))
            problem = e.message ?: e.toString()
            main.post { hangUp(app, "failed") }
        }
    }

    private fun dispose() {
        try { dc?.unregisterObserver() } catch (_: Throwable) {}
        try { dc?.close() } catch (_: Throwable) {}
        try { dc?.dispose() } catch (_: Throwable) {}
        try { pc?.close() } catch (_: Throwable) {}
        try { pc?.dispose() } catch (_: Throwable) {}
        try { source?.dispose() } catch (_: Throwable) {}
        try { factory?.dispose() } catch (_: Throwable) {}
        try { adm?.release() } catch (_: Throwable) {}
        dc = null; pc = null; track = null; source = null; factory = null; adm = null
        offer = ""; sessionId = ""; charged = 0.0; since = 0L; muted = false
        routing = false
        main.post { main.removeCallbacks(hisDone); main.removeCallbacks(hersDone); his.setLength(0); hers.setLength(0)
            turns.clear(); unrouted.clear() }
        synchronized(seen) { seen.clear() }
    }

    /* A create or set call on the peer connection, waited for. */
    private fun await(step: (SdpObserver) -> Unit): SessionDescription {
        val done = CountDownLatch(1)
        var out: SessionDescription? = null
        var err: String? = null
        val o = object : SdpObserver {
            override fun onCreateSuccess(d: SessionDescription?) { out = d; done.countDown() }
            override fun onSetSuccess() { done.countDown() }
            override fun onCreateFailure(e: String?) { err = e; done.countDown() }
            override fun onSetFailure(e: String?) { err = e; done.countDown() }
        }
        step(o)
        if (!done.await(10, TimeUnit.SECONDS)) throw IllegalStateException("WebRTC did not answer")
        err?.let { throw IllegalStateException(it) }
        return out ?: SessionDescription(SessionDescription.Type.OFFER, "")
    }

    // -- the data channel --------------------------------------------------------------------

    private fun send(event: JSONObject): Boolean {
        val d = dc ?: return false
        if (d.state() != DataChannel.State.OPEN) return false
        return d.send(DataChannel.Buffer(ByteBuffer.wrap(event.toString().toByteArray()), false))
    }

    @Volatile private var ending = false
    // The goodbye's quiet wait, reset while she still talks, and the hard cap on it, which nothing
    // resets (14 Nov 2026: one timer did both, so talking could hold the call open).
    // Why the goodbye ends it, for the record: "tool" when she chose end_call, "silence" when nobody
    // spoke. His own tap is "hangup" and his spoken "hang up" is "asked".
    @Volatile private var endWhy = "tool"
    private val endNow = Runnable { if (live) hangUpFromAnywhere(endWhy) }
    private val endCap = Runnable { if (live) hangUpFromAnywhere(endWhy) }

    /* Silence. A call he never speaks on ends a minute after her last word; any call ends after his
       silence setting with nobody talking. She says one line first, then it ends (14 Nov 2026:
       Ada's call stayed open 7 minutes and nothing was said). */
    private const val SILENCE_TICK_MS = 5_000L
    private const val NO_ANSWER_MS = 60_000L
    @Volatile private var silenceMs = 8 * 60_000L
    private val watchSilence: Runnable = object : Runnable {
        override fun run() {
            if (state != State.LIVE || ending) return
            val now = SystemClock.elapsedRealtime()
            val last = maxOf(heardAt, herAt, since)
            val heHasSpoken = heardAt > 0
            val quiet = now - last
            val busy = routing || toolsRunning.get() > 0
            if (!busy && (quiet > silenceMs || (!heHasSpoken && herAt > 0 && quiet > NO_ANSWER_MS))) {
                instruct("He has not said anything. Say in one short sentence that you will text him " +
                    "instead, then stop.")
                send(JSONObject().put("type", "response.create"))
                endWhy = "silence"
                ending = true
                main.postDelayed(endNow, ENDING_QUIET_MS)
                main.postDelayed(endCap, ENDING_CAP_MS)
                return
            }
            main.postDelayed(this, SILENCE_TICK_MS)
        }
    }

    /* Every finished line goes to the laptop, to this call's record, as the web sends it. Posted on
       the io thread, so the end, posted there too, always comes after the last line. */
    private fun keep(who: String, text: String) {
        val id = callId
        if (id.isBlank()) return
        io.execute {
            try { post("/api/voice/log", JSONObject().put("caller", id).put("who", who).put("text", text)) }
            catch (e: Throwable) { Log.i(TAG, "a line did not reach the daemon: $e") }
        }
    }

    /* "Hang up", "bye", "end the call": the call ends on his words, not only when she picks the tool. */
    private val HANG = Regex("\\b(hang ?up|bye|good ?bye|end (the|this) call|cut (the|this) call)\\b", RegexOption.IGNORE_CASE)
    private var appRef: Context? = null
    private fun hangUpFromAnywhere(why: String) { appRef?.let { hangUp(it, why) } }

    private fun onEvent(app: Context, raw: String) {
        appRef = app
        val msg = try { JSONObject(raw) } catch (_: Throwable) { return }
        val type = msg.optString("type")
        val inner = msg.optJSONObject("event")?.optString("type").orEmpty()
        synchronized(seen) { seen.add(if (type == "response.event") "response.event/$inner" else type) }
        // Every event, so the log shows what the web handles that this does not.
        Log.i(TAG, "event $type${if (inner.isNotEmpty()) "/$inner" else ""} ${raw.take(300)}")
        when (type) {
            "session.started" -> {
                if (muted) send(JSONObject().put("type", "session.input_audio.mute"))
                // The web says the mode once per session; Ask, as the web defaults to.
                send(JSONObject().put("type", "session.instructions.append").put("delegation_id", JSONObject.NULL)
                    .put("content", "Mode is Ask: propose, read the readback to him, wait for his yes."))
                // No recorded greeting plays here, so she takes the first turn.
                send(JSONObject().put("type", "response.create"))
            }
            "session.usage.updated" -> charged = msg.optJSONObject("usage")?.optDouble("seconds", charged) ?: charged
            "session.closed" -> {
                charged = msg.optJSONObject("usage")?.optDouble("seconds", charged) ?: charged
                closed?.countDown()
            }
            "session.input_transcript.delta" -> heardDelta(msg.optString("delta"))
            "session.output_transcript.delta" -> {
                herDelta(msg.optString("delta"))
                // Her first words on the data channel: the nearest sign of remote audio this side
                // can see. It is not proof that he heard it.
                if (!spoke) {
                    spoke = true
                    Diagnosis.record("ncall_first_speech", mapOf("call_key" to key(),
                        "duration_ms" to if (answeredAt > 0) SystemClock.elapsedRealtime() - answeredAt else 0L))
                }
                if (ending) {
                    main.removeCallbacks(endNow)
                    main.postDelayed(endNow, ENDING_QUIET_MS)
                }
            }
            "response.event" -> {
                val ev = msg.optJSONObject("event") ?: return
                if (ev.optString("type") != "response.output_item.done") return
                val item = ev.optJSONObject("item") ?: return
                if (item.optString("type") != "function_call") return
                tools.execute { runTool(item.optString("call_id"), item.optString("name"), item.optString("arguments")) }
            }
        }
    }

    /* A tool call, forwarded whole to the daemon's one door, and its result handed back. No
       card, no referee, no auto send: see the spike's list of what is missing. */
    private fun runTool(callId: String, name: String, rawArgs: String) {
        toolsRunning.incrementAndGet()
        try { runToolNow(callId, name, rawArgs) } finally { toolsRunning.decrementAndGet() }
    }

    private fun runToolNow(callId: String, name: String, rawArgs: String) {
        val args = try { if (rawArgs.isBlank()) JSONObject() else JSONObject(rawArgs) } catch (_: Throwable) { JSONObject() }
        val output = try {
            val got = post("/api/voice/tool", JSONObject().put("name", name).put("args", args)
                .put("view", "all").put("session_id", sessionId))
            val result = got.opt("result")
            if (name == "end_call" && (result as? JSONObject)?.optBoolean("hangup") == true) {
                endWhy = "tool"
                ending = true
                main.postDelayed(endCap, ENDING_CAP_MS)
            }
            result?.toString() ?: "null"
        } catch (e: Throwable) {
            "that failed: ${e.message}"
        }
        Log.i(TAG, "tool $name -> ${output.take(200)}")
        send(JSONObject().put("type", "response.item.create").put("item", JSONObject()
            .put("type", "function_call_output").put("call_id", callId).put("output", output)))
        send(JSONObject().put("type", "response.create"))
    }

    // -- Jev routes his lines to the agent --------------------------------------------------------
    //
    // The web's routeLine (voiceSession.js), here. His words arrive as transcript pieces; a line
    // ends after the turn gap of quiet. Jev says whether the voice can answer it or the agent
    // itself must; at ROUTE_AT or above his exact words go to the agent through the tool door,
    // progress is said as commentary, and the answer is handed to the voice. The daemon refuses a
    // route right after a propose, and the voice's own ask or propose right after a route.
    // Line state lives on the main thread; the posts run on the tool threads.

    private const val ROUTE_AT = 0.7
    private const val SEND_LINES = 3
    private const val QUIET_MS = 1_500L
    private const val WAIT_READ_MS = 55_000
    private val SEND_IT = Regex("\\b(send|pass|give|forward|put|take)\\b[^.?!]{0,24}\\bto (the |my )?(agent|chat)\\b", RegexOption.IGNORE_CASE)
    private val NOT = Regex("\\b(don'?t|do not|never|not)\\b", RegexOption.IGNORE_CASE)
    private val WORD = Regex("[\\p{L}\\p{N}]")
    @Volatile private var gapMs = 2_500L
    @Volatile private var routing = false
    private val toolsRunning = java.util.concurrent.atomic.AtomicInteger(0)
    @Volatile private var heardAt = 0L
    @Volatile private var herAt = 0L
    private val his = StringBuilder()
    private val hers = StringBuilder()
    private val turns = ArrayList<JSONObject>()
    private val unrouted = ArrayList<String>()
    private val hisDone = Runnable { hisLine() }
    private val hersDone = Runnable { hersLine() }

    private fun heardDelta(d: String) {
        if (d.isEmpty()) return
        heardAt = SystemClock.elapsedRealtime()
        main.post { his.append(d); main.removeCallbacks(hisDone); main.postDelayed(hisDone, gapMs) }
    }

    private fun herDelta(d: String) {
        if (d.isEmpty()) return
        herAt = SystemClock.elapsedRealtime()
        main.post { hers.append(d); main.removeCallbacks(hersDone); main.postDelayed(hersDone, gapMs) }
    }

    private fun hersLine() {
        val text = hers.toString().trim(); hers.setLength(0)
        if (WORD.containsMatchIn(text)) { turns.add(JSONObject().put("who", "voice").put("text", text)); keep("voice", text) }
    }

    private fun sendsIt(text: String): Boolean {
        if (NOT.containsMatchIn(text)) return false
        if (SEND_IT.containsMatchIn(text)) return true
        val name = Regex.escape(who)
        return who.isNotBlank() && Regex("\\b(send|pass|give|forward|put|take)\\b[^.?!]{0,24}\\bto $name\\b",
            RegexOption.IGNORE_CASE).containsMatchIn(text)
    }

    private fun hisLine() {
        val text = his.toString().trim(); his.setLength(0)
        if (!WORD.containsMatchIn(text)) return
        val before = org.json.JSONArray(turns.takeLast(6))
        turns.add(JSONObject().put("who", "you").put("text", text))
        keep("you", text)
        // Short lines only, so "say bye to Asha for me" is not a hang up.
        if (HANG.containsMatchIn(text) && !NOT.containsMatchIn(text) && text.split(Regex("\\s+")).size <= 8) {
            Log.i(TAG, "he asked to end the call: $text")
            hangUpFromAnywhere("asked")
            return
        }
        unrouted.add(text); while (unrouted.size > SEND_LINES) unrouted.removeAt(0)
        val sid = sessionId
        if (routing || toolsRunning.get() > 0 || state != State.LIVE || sid.isBlank()) return
        val direct = sendsIt(text)
        tools.execute {
            val yes = direct || try {
                val got = post("/api/voice/judge", JSONObject().put("kind", "route").put("agent", who)
                    .put("line", text).put("turns", before))
                got.optBoolean("to_agent") && got.optDouble("p", 0.0) >= ROUTE_AT
            } catch (e: Throwable) { false }
            if (!yes) return@execute
            main.post {
                if (routing || toolsRunning.get() > 0 || state != State.LIVE || sessionId != sid) return@post
                val words = if (direct) unrouted.joinToString(" ") else text
                unrouted.clear()
                routing = true
                tools.execute { route(words) }
            }
        }
    }

    private fun tool(name: String, args: JSONObject, readMs: Int = 25_000): Any? =
        post("/api/voice/tool", JSONObject().put("name", name).put("args", args).put("view", "all")
            .put("session_id", sessionId), readMs).opt("result")

    private fun instruct(text: String) = send(JSONObject().put("type", "session.instructions.append")
        .put("delegation_id", JSONObject.NULL).put("content", text.take(1500)))

    private fun route(words: String) {
        val sid = sessionId
        try {
            val started = try { tool("route", JSONObject().put("text", words)) as? JSONObject } catch (_: Throwable) { null }
            val id = started?.takeIf { it.optBoolean("ok") }?.optString("id").orEmpty()
            // Not sent: the voice was told nothing, so it answers him as it would have.
            if (id.isBlank()) return
            Log.i(TAG, "route $id: his words went to $who")
            instruct("His last words went to your agent self, $who with the files and the work, word for word, " +
                "and it is answering them now. Its answer will be handed to you. Do not answer them yourself, " +
                "and do not call ask_agent or propose for them. If you have not spoken since he finished, say " +
                "only a short holding line, like \"Let me look.\" Then wait.")
            var step = 0
            while (state == State.LIVE && sessionId == sid) {
                val r = try { tool("route_wait", JSONObject().put("id", id).put("step", step), WAIT_READ_MS) as? JSONObject }
                    catch (_: Throwable) { null }
                if (state != State.LIVE || sessionId != sid) return
                if (r == null || (!r.optBoolean("done") && !r.optBoolean("quiet") && !r.has("step"))) { answered(""); return }
                if (r.optBoolean("done")) { answered(if (r.optBoolean("ok")) r.optString("reply") else ""); return }
                if (r.optBoolean("quiet")) continue
                step = r.optInt("step", step + 1)
                progress(r.optJSONArray("doing"))
            }
        } finally {
            // Only this call's flag: a newer call clears and sets its own.
            if (sessionId == sid || sessionId.isBlank()) routing = false
        }
    }

    /* His numbers: about 8 s in, then one every 25 to 30 s. Skipped while either of them talks. */
    private fun progress(doing: org.json.JSONArray?) {
        val now = SystemClock.elapsedRealtime()
        // His line is open until the turn gap passes; hers needs only a moment.
        if (now - heardAt < gapMs || now - herAt < QUIET_MS) return
        val steps = (0 until (doing?.length() ?: 0)).map { doing!!.optString(it) }.filter { it.isNotBlank() }
        val text = if (steps.isEmpty()) "$who, your agent self, is still on his question."
            else "$who, your agent self, is still on his question: ${steps.joinToString(", then ")}."
        send(JSONObject().put("type", "session.commentary.append").put("delegation_id", JSONObject.NULL)
            .put("content", text.take(600)))
    }

    private fun answered(reply: String) {
        instruct(if (reply.isNotBlank())
            "$who, your agent self, answered his words: $reply\nSay this to him now in two or three plain " +
                "sentences, in the first person, in its words. No lists, no file paths. Then wait."
            else "No answer came from $who in time. Tell him in one short sentence that you will follow up in the chat.")
        send(JSONObject().put("type", "response.create"))
    }

    // -- the daemon ------------------------------------------------------------------------------

    /* A JSON post to the daemon, as the rest of the app does it: plain HTTPS over the tailnet,
       no other credential. */
    private fun post(path: String, body: JSONObject, readMs: Int = 25_000): JSONObject {
        val c = URL(Daemon.base + path).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 8000; c.readTimeout = readMs
            c.requestMethod = "POST"; c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(body.toString().toByteArray()) }
            val code = c.responseCode
            val text = (if (code in 200..299) c.inputStream else c.errorStream)?.use { String(it.readBytes()) }.orEmpty()
            val json = try { JSONObject(text) } catch (_: Throwable) { JSONObject() }
            if (code !in 200..299) throw IllegalStateException(json.optString("error").ifBlank { "HTTP $code" })
            return json
        } finally {
            c.disconnect()
        }
    }
}
