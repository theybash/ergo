package dev.ergo.app

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.util.Log
import android.webkit.ValueCallback
import android.webkit.WebChromeClient

/* The phone's file picker, for the floating chat. A window over a game cannot start a picker and
   get its answer back: only an activity can. So this one opens it, sees nothing itself, hands the
   files to the chat, and goes. */
class FilePick : Activity() {

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        val request = current?.takeIf { it.id == requestId }
        if (request == null) { finish(); return }
        if (saved != null) return      // brought back after Android let it go: the picker is still open
        try {
            @Suppress("DEPRECATION")
            startActivityForResult(request.intent, PICK)
        } catch (e: Throwable) {
            Log.w("CCFloat", "no picker", e)
            give(null)
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        @Suppress("DEPRECATION")
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != PICK) return
        // Several picked: each is in the clip. One: the plain answer.
        if (resultCode != RESULT_OK) { give(null); return }
        val many = data?.clipData?.let { c -> (0 until c.itemCount).mapNotNull { c.getItemAt(it).uri } }
        give(if (!many.isNullOrEmpty()) many.toTypedArray() else WebChromeClient.FileChooserParams.parseResult(resultCode, data))
    }

    private val requestId: Long get() = intent.getLongExtra(EXTRA_REQUEST, 0L)

    private fun give(files: Array<Uri>?) {
        complete(requestId, files)
        finish()
        overridePendingTransition(0, 0)
    }

    companion object {
        private const val PICK = 7
        const val EXTRA_REQUEST = "file_request"
        private class Request(
            val id: Long,
            val intent: Intent,
            val callback: ValueCallback<Array<Uri>>,
            val done: () -> Unit,
        )
        private var current: Request? = null
        private var sequence = 0L

        fun begin(intent: Intent, callback: ValueCallback<Array<Uri>>, done: () -> Unit): Long {
            current?.let { complete(it.id, null) }
            val id = ++sequence
            current = Request(id, intent, callback, done)
            return id
        }

        fun complete(id: Long, files: Array<Uri>?) {
            val request = current?.takeIf { it.id == id } ?: return
            current = null
            try { request.callback.onReceiveValue(files) } catch (_: RuntimeException) {}
            request.done()
        }
    }
}
