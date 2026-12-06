package dev.ergo.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle

class LauncherActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent.action == null || intent.action == Intent.ACTION_MAIN) {
            // The launcher opens the console with no caller-supplied data or extras.
            startActivity(Intent(this, ConsoleActivity::class.java).setAction(Intent.ACTION_MAIN))
        }
        finish()
    }
}
