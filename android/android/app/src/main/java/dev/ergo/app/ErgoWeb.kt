package dev.ergo.app

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Log
import android.webkit.WebSettings
import android.webkit.WebView
import androidx.webkit.WebViewFeature
import java.net.URI
import java.net.URISyntaxException
import java.util.Locale

internal object ErgoWeb {
    val hasMessageListener: Boolean by lazy {
        WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER).also { supported ->
            if (!supported) {
                Log.w("ErgoWeb", "Android WebView lacks WEB_MESSAGE_LISTENER. Native bridge and float keyboard are disabled.")
            }
        }
    }

    fun origin(url: String?): String? {
        if (url == null) return null
        val uri = try {
            URI(url)
        } catch (_: URISyntaxException) {
            return null
        }
        val scheme = uri.scheme?.lowercase(Locale.ROOT)
        val defaultPort = when (scheme) {
            "https" -> 443
            "http" -> 80
            else -> return null
        }
        val host = uri.host?.lowercase(Locale.ROOT) ?: return null
        val port = uri.port
        if (uri.rawUserInfo != null || port == 0 || port > 65535) return null
        return if (port == -1 || port == defaultPort) "$scheme://$host" else "$scheme://$host:$port"
    }

    fun matches(url: String?, home: String? = Daemon.base): Boolean {
        val trusted = origin(home) ?: return false
        return origin(url) == trusted
    }

    fun restrict(web: WebView) {
        web.settings.apply {
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        }
    }

    fun openExternal(context: Context, url: Uri) {
        if (url.scheme?.lowercase(Locale.ROOT) !in setOf("https", "http", "mailto", "tel", "geo")) return
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, url).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: ActivityNotFoundException) {
        } catch (_: SecurityException) {
        }
    }
}
