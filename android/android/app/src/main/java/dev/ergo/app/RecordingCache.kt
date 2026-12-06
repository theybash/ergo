package dev.ergo.app

import android.content.Context
import java.util.concurrent.atomic.AtomicBoolean

/* Android can kill a recorder before its normal cleanup. Only temporary microphone files
   belong here. Keep recent files clear of cleanup while a recorder or a send may own them. */
object RecordingCache {
    private val checked = AtomicBoolean(false)
    private val name = Regex("(memo-[0-9]+[.]wav|(quick-note|voice-note)-[0-9]+[.]m4a)")
    private const val KEEP_MS = 24 * 60 * 60 * 1000L

    fun prune(ctx: Context) {
        if (!checked.compareAndSet(false, true)) return
        val cache = ctx.applicationContext.cacheDir
        Thread({
            val cutoff = System.currentTimeMillis() - KEEP_MS
            cache.listFiles()?.forEach { file ->
                if (name.matches(file.name) && file.isFile && file.lastModified() in 1 until cutoff) {
                    file.delete()
                }
            }
        }, "cc-recording-cache").start()
    }
}
