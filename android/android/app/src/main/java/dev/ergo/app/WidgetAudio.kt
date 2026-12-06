package dev.ergo.app

import android.content.Context
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaMuxer
import java.io.File
import java.nio.ByteBuffer

internal object WidgetAudio {
    // Ten minutes of mono AAC at 32 kbps use about 2.4 MB. Each cut starts on an audio frame.
    private const val SEGMENT_US = 600_000_000L

    fun parts(c: Context, n: WidgetNote): List<File> {
        val source = n.audio(c)
        if (n.length < SEGMENT_US / 1000 && source.length() < 24_000_000) return listOf(source)
        val dir = File(n.folder(c), "parts")
        if (!dir.isDirectory) {
            val temp = File(n.folder(c), "building")
            temp.deleteRecursively()
            check(temp.mkdir())
            try {
                split(source, temp)
                check(temp.renameTo(dir))
            } finally { temp.deleteRecursively() }
        }
        return dir.listFiles()!!.sortedBy { it.name }.also { check(it.isNotEmpty()) }
    }

    private fun split(source: File, dir: File) {
        val input = MediaExtractor()
        var output: MediaMuxer? = null
        try {
            input.setDataSource(source.path)
            val track = (0 until input.trackCount).first { input.getTrackFormat(it).getString("mime")?.startsWith("audio/") == true }
            val format = input.getTrackFormat(track)
            val duration = if (format.containsKey("durationUs")) format.getLong("durationUs") else Long.MAX_VALUE
            input.selectTrack(track)
            val buffer = ByteBuffer.allocateDirect(128 * 1024)
            val info = MediaCodec.BufferInfo()
            var start = 0L
            var index = 0
            var outTrack = 0
            while (input.sampleTime >= 0) {
                val time = input.sampleTime
                if (output == null || (time - start >= SEGMENT_US && duration - time >= 1_000_000)) {
                    output?.stop(); output?.release(); output = null
                    val file = File(dir, (++index).toString().padStart(2, '0') + ".m4a")
                    output = MediaMuxer(file.path, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
                    outTrack = output.addTrack(format)
                    output.start()
                    start = time
                }
                buffer.clear()
                val size = input.readSampleData(buffer, 0)
                if (size < 0) break
                info.set(0, size, time - start, MediaCodec.BUFFER_FLAG_KEY_FRAME)
                output.writeSampleData(outTrack, buffer, info)
                if (!input.advance()) break
            }
            output?.stop()
        } finally {
            output?.release()
            input.release()
        }
    }
}
