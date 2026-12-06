package dev.ergo.app

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.telecom.DisconnectCause
import android.util.Log
import androidx.core.telecom.CallAttributesCompat
import androidx.core.telecom.CallControlScope
import androidx.core.telecom.CallEndpointCompat
import androidx.core.telecom.CallsManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/* the front desk as a real Android call, the way WhatsApp and Telegram do it: Ergo registers with the
   phone system as a self-managed calling app (Core-Telecom), and every the front desk call, ringing in for
   an urgent item or started from the orb, is a call the system knows. So Bluetooth and the watch
   can answer and hang up, another incoming call puts the front desk on hold instead of talking over him,
   and audio routing follows the call.

   The audio itself is still the WebRTC call in the page. This only tells Android a call is there
   and carries its decisions back: hold pauses the front desk, resume resumes him, a hang up from anywhere
   ends him. If registering fails on a phone, all of this stays off and calls work as before. */
object DeskTelecom {

    private const val TAG = "CCTelecom"
    private val calls = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val main = Handler(Looper.getMainLooper())
    private var manager: CallsManager? = null
    // The session exists while Android is still adding the call.
    private class Session(val incoming: Boolean) {
        var control: CallControlScope? = null
        var answered = false
        var endCause: Int? = null
    }
    private var active: Session? = null

    /* Telecom owns the audio route while the call is registered. */
    @Volatile private var endpoints: List<CallEndpointCompat> = emptyList()
    @Volatile var endpoint: CallEndpointCompat? = null
        private set

    private val missed = Runnable {
        val session = active
        if (session != null && session.incoming && !session.answered) end(DisconnectCause.MISSED)
    }

    /* A switch on the Config page. Telegram keeps the phone system off on phones that are not
       Google's, because some implement it badly; Signal decides per model. Here the owner decides. */
    fun enabled(ctx: Context) = ctx.getSharedPreferences("desk_calls", Context.MODE_PRIVATE).getBoolean("telecom", true)

    fun setEnabled(ctx: Context, on: Boolean) {
        ctx.getSharedPreferences("desk_calls", Context.MODE_PRIVATE).edit().putBoolean("telecom", on).apply()
    }

    private fun ready(ctx: Context): CallsManager? {
        if (!enabled(ctx)) return null
        manager?.let { return it }
        return try {
            CallsManager(ctx.applicationContext).also {
                it.registerAppWithTelecom(CallsManager.CAPABILITY_BASELINE)
                manager = it
            }
        } catch (e: Throwable) {
            Log.i(TAG, "the phone system would not take Ergo as a calling app: $e")
            null
        }
    }

    private fun begin(ctx: Context, caller: String, incoming: Boolean) {
        if (active != null) return
        val m = ready(ctx) ?: return
        val session = Session(incoming)
        active = session
        val attrs = CallAttributesCompat(
            displayName = caller,
            address = Uri.parse("ergo:" + caller.lowercase().replace(' ', '-')),
            direction = if (incoming) CallAttributesCompat.DIRECTION_INCOMING else CallAttributesCompat.DIRECTION_OUTGOING,
            callType = CallAttributesCompat.CALL_TYPE_AUDIO_CALL,
        )
        calls.launch {
            try {
                m.addCall(attrs,
                    onAnswer = { _ -> withContext(Dispatchers.Main.immediate) {
                        if (active === session && session.endCause == null) answerFromSystem(ctx, session)
                    } },
                    onDisconnect = { _ -> withContext(Dispatchers.Main.immediate) {
                        if (active === session && session.endCause == null) hungUpBySystem(ctx)
                    } },
                    onSetActive = { main.post { if (active === session) resume() } },
                    onSetInactive = { main.post { if (active === session) hold() } },
                ) {
                    val control = this
                    launch(Dispatchers.Main.immediate) {
                        session.control = control
                        val cause = session.endCause
                        if (cause != null) {
                            disconnect(session, control, cause)
                            return@launch
                        }
                        launch { availableEndpoints.collect { if (active === session) endpoints = it } }
                        launch { currentCallEndpoint.collect { if (active === session) endpoint = it } }
                        try {
                            if (!incoming) setActive()
                            else if (session.answered) answer(CallAttributesCompat.CALL_TYPE_AUDIO_CALL)
                        } catch (e: Exception) {
                            Log.w(TAG, "could not activate the call", e)
                        }
                    }
                }
            } catch (e: Exception) {
                Log.i(TAG, "the call did not register: $e")
            } finally {
                forget(session)
            }
        }
    }

    /* An urgent ring. Another ring can arrive while Android still has the first on screen. */
    fun incoming(ctx: Context, name: String) {
        begin(ctx, name.ifBlank { "Ergo" }, incoming = true)
        val session = active ?: return
        if (!session.incoming || session.answered || session.endCause != null) return
        main.removeCallbacks(missed)
        main.postDelayed(missed, 45_000)
    }

    /* The answer to a ring, or a call started from the console. */
    fun started(ctx: Context) {
        DeskCall.stop(ctx)
        val session = active
        if (session == null) {
            begin(ctx, "Ergo", incoming = false)
        } else if (session.incoming && !session.answered && session.endCause == null) {
            session.answered = true
            main.removeCallbacks(missed)
            session.control?.let { c -> calls.launch {
                try { c.answer(CallAttributesCompat.CALL_TYPE_AUDIO_CALL) } catch (_: Exception) {}
            } }
        }
    }

    /* The loudspeaker, or back to the earpiece (or a headset when one is on). False when no call
       is registered with Telecom, and then the caller sets the route itself. */
    fun route(speaker: Boolean): Boolean {
        val c = active?.control ?: return false
        val order = if (speaker) listOf(CallEndpointCompat.TYPE_SPEAKER)
            else listOf(CallEndpointCompat.TYPE_BLUETOOTH, CallEndpointCompat.TYPE_WIRED_HEADSET, CallEndpointCompat.TYPE_EARPIECE)
        val ep = order.firstNotNullOfOrNull { t -> endpoints.firstOrNull { it.type == t } } ?: return false
        if (endpoint?.type == ep.type) return true
        calls.launch {
            try { Log.i(TAG, "route to ${ep.name}: " + c.requestEndpointChange(ep)) } catch (e: Throwable) { Log.i(TAG, "route refused: $e") }
        }
        return true
    }

    fun endpointNames(): List<String> = endpoints.map { it.name.toString() + ":" + it.type }

    /* The page ended the call. */
    fun stopped() = end(DisconnectCause.LOCAL)

    /* Declined from the call screen or the notification. */
    fun declined() = end(DisconnectCause.REJECTED)

    private fun end(cause: Int) {
        val session = active ?: return
        if (session.endCause != null) return
        main.removeCallbacks(missed)
        session.endCause = cause
        session.control?.let { c -> calls.launch { disconnect(session, c, cause) } }
    }

    private suspend fun disconnect(session: Session, c: CallControlScope, cause: Int) {
        try { c.disconnect(DisconnectCause(cause)) } catch (_: Exception) {}
        finally { forget(session) }
    }

    private fun forget(session: Session) {
        if (active !== session) return
        main.removeCallbacks(missed)
        active = null
        endpoints = emptyList()
        endpoint = null
    }

    // -- what the system decides ------------------------------------------------------

    private fun answerFromSystem(ctx: Context, session: Session) {
        // Answered from a headset or watch: open the front desk as the call screen's Answer does.
        if (session.answered) return
        session.answered = true
        main.removeCallbacks(missed)
        DeskCall.stop(ctx)
        // The NativeCall spike takes it when its switch is on.
        if (NativeCall.answerLastRing(ctx)) return
        ctx.startActivity(android.content.Intent(ctx, ConsoleActivity::class.java)
            .putExtra(ConsoleActivity.EXTRA_GO, "voice")
            .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK or android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP))
    }

    private fun hungUpBySystem(ctx: Context) {
        DeskCall.stop(ctx)
        if (CommandService.callLive) CommandService.hangUp(ctx)
    }

    private fun hold() {
        if (CommandService.callLive && !CommandService.paused) CCNativePlugin.send(org.json.JSONObject().put("do", "pause"))
    }

    private fun resume() {
        if (CommandService.callLive && CommandService.paused) CCNativePlugin.send(org.json.JSONObject().put("do", "pause"))
    }
}
