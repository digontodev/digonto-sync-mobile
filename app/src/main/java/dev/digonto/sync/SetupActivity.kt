package dev.digonto.sync

import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.google.android.material.button.MaterialButton
import kotlinx.coroutines.launch

/** First screen: enter the home server address, the same join as the desktop app. */
class SetupActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_setup)

        val input = findViewById<com.google.android.material.textfield.TextInputEditText>(R.id.server_input)
        val error = findViewById<TextView>(R.id.join_error)
        val progress = findViewById<com.google.android.material.progressindicator.LinearProgressIndicator>(R.id.join_progress)
        val button = findViewById<MaterialButton>(R.id.join_button)

        input.setText(SyncEngine.server())
        error.visibility = View.GONE

        button.setOnClickListener {
            val server = input.text?.toString()?.trim().orEmpty()
            if (server.isEmpty()) {
                error.setText(R.string.err_empty_server)
                error.visibility = View.VISIBLE
                return@setOnClickListener
            }
            button.isEnabled = false
            button.setText(R.string.joining)
            error.visibility = View.GONE
            progress.visibility = View.VISIBLE
            lifecycleScope.launch {
                try {
                    val join = SyncEngine.joinInfo(server, this@SetupActivity)
                    SyncEngine.configure(join, this@SetupActivity)
                    EngineStarter.start(this@SetupActivity)
                    startActivity(Intent(this@SetupActivity, MainActivity::class.java))
                    finish()
                } catch (e: Exception) {
                    error.setText(R.string.err_could_not_join)
                    error.visibility = View.VISIBLE
                    button.isEnabled = true
                    button.setText(R.string.join_button)
                    progress.visibility = View.GONE
                }
            }
        }
    }
}
