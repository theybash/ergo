package dev.ergo.app

import android.graphics.Typeface
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.BulletSpan
import android.text.style.RelativeSizeSpan
import android.text.style.StyleSpan
import android.text.style.TypefaceSpan

/* The few parts of markdown an agent's answer uses, drawn as text styles instead of raw marks: headings, bold, italic, code, bullets and
   links (their words; the address is dropped). Anything else stays as written. */
object Md {
    private val inline = Regex("""\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)|(?<![*\w])\*([^*\s][^*]*?)\*(?!\*)""")

    fun spans(md: String): CharSequence {
        val out = SpannableStringBuilder()
        val lines = md.replace("\r\n", "\n").trimEnd().split("\n")
        var inCode = false
        lines.forEachIndexed { i, raw ->
            if (raw.trimStart().startsWith("```")) { inCode = !inCode; return@forEachIndexed }
            val start = out.length
            when {
                inCode -> {
                    out.append(raw)
                    out.setSpan(TypefaceSpan("monospace"), start, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                Regex("""^#{1,6}\s+""").containsMatchIn(raw) -> {
                    line(out, raw.replace(Regex("""^#{1,6}\s+"""), ""))
                    out.setSpan(StyleSpan(Typeface.BOLD), start, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                    out.setSpan(RelativeSizeSpan(1.08f), start, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                Regex("""^\s*[-*•]\s+""").containsMatchIn(raw) -> {
                    line(out, raw.replace(Regex("""^\s*[-*•]\s+"""), ""))
                    out.setSpan(BulletSpan(18), start, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                else -> line(out, raw)
            }
            if (i < lines.size - 1) out.append("\n")
        }
        return out
    }

    /* One line with its inline marks turned into styles. */
    private fun line(out: SpannableStringBuilder, text: String) {
        var at = 0
        for (m in inline.findAll(text)) {
            out.append(text, at, m.range.first)
            val g = m.groupValues
            val s = out.length
            when {
                g[1].isNotEmpty() || g[2].isNotEmpty() -> {
                    out.append(g[1].ifEmpty { g[2] })
                    out.setSpan(StyleSpan(Typeface.BOLD), s, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                g[3].isNotEmpty() -> {
                    out.append(g[3])
                    out.setSpan(TypefaceSpan("monospace"), s, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
                g[4].isNotEmpty() -> out.append(g[4])
                else -> {
                    out.append(g[6])
                    out.setSpan(StyleSpan(Typeface.ITALIC), s, out.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                }
            }
            at = m.range.last + 1
        }
        out.append(text, at, text.length)
    }
}
