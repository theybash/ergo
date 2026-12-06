package dev.ergo.app

import android.content.Context
import android.util.AttributeSet
import com.getcapacitor.CapacitorWebView

class ErgoCapacitorWebView(context: Context, attrs: AttributeSet) : CapacitorWebView(context, attrs) {
    init {
        ErgoWeb.restrict(this)
    }

    override fun addJavascriptInterface(obj: Any, name: String) {
        // Capacitor can fall back to a bridge visible to every frame. Only its origin-bound
        // WebMessageListener may register in this view.
    }
}
