package dev.digonto.sync

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.google.android.material.progressindicator.LinearProgressIndicator
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.NumberFormat

/** Main screen: status of the DigontoSync folder, like the desktop window. */
class MainActivity : AppCompatActivity() {

    private val recentAdapter = RecentAdapter()
    private var paused = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // First run: not joined yet -> ask for the home server address.
        SyncEngine.load(this)
        if (!SyncEngine.joined()) {
            startActivity(Intent(this, SetupActivity::class.java))
            finish()
            return
        }
        setContentView(R.layout.activity_main)

        findViewById<RecyclerView>(R.id.recent_list).apply {
            layoutManager = LinearLayoutManager(this@MainActivity)
            adapter = recentAdapter
            isNestedScrollingEnabled = false
        }

        findViewById<Button>(R.id.pause_button).setOnClickListener {
            lifecycleScope.launch {
                try {
                    EngineStarter.pause(!paused, this@MainActivity)
                    paused = !paused
                    findViewById<Button>(R.id.pause_button).text =
                        getString(if (paused) R.string.button_resume else R.string.button_pause)
                } catch (e: Exception) { }
            }
        }
        findViewById<Button>(R.id.rescan_button).setOnClickListener {
            lifecycleScope.launch {
                try { SyncEngine.rescan(this@MainActivity) } catch (e: Exception) { }
            }
        }
        findViewById<Button>(R.id.panel_button).setOnClickListener {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(SyncEngine.panelUrl(this))))
        }
        findViewById<Button>(R.id.stop_button).setOnClickListener {
            AlertDialog.Builder(this)
                .setTitle(R.string.stopped_title)
                .setMessage(R.string.stopped_text)
                .setPositiveButton(R.string.button_stop) { _, _ ->
                    EngineStarter.shutdown(this)
                    finish()
                }
                .setNegativeButton(android.R.string.cancel, null)
                .show()
        }

        lifecycleScope.launch {
            while (true) {
                val s = SyncEngine.status(this@MainActivity)
                draw(s)
                if (!s.running && SyncEngine.joined()) {
                    EngineStarter.start(this@MainActivity)   // like Restart=on-failure
                }
                delay(2000)
            }
        }
    }

    private fun draw(s: SyncEngine.Status) {
        val state = findViewById<TextView>(R.id.state_text)
        val detail = findViewById<TextView>(R.id.detail_text)
        val progress = findViewById<LinearProgressIndicator>(R.id.progress)
        val device = findViewById<TextView>(R.id.device_text)

        when {
            !s.joined -> state.setText(R.string.stopped_title)
            !s.running -> state.setText(R.string.state_disconnected)
            s.paused -> state.setText(R.string.toast_paused)
            else -> when (s.state) {
                "idle" -> state.setText(R.string.state_idle)
                "scan", "scanning" -> state.setText(R.string.state_scanning)
                "syncing" -> state.setText(R.string.state_syncing)
                "error" -> state.setText(R.string.state_error)
                else -> state.text = s.state.ifEmpty { getString(R.string.state_idle) }
            }
        }

        val nf = NumberFormat.getInstance()
        detail.text = getString(R.string.label_files) + ": " + nf.format(s.files) +
            "\n" + getString(R.string.label_bytes) + ": " + nf.format(s.bytes) +
            (if (s.needBytes > 0) "\n" + getString(R.string.state_syncing) + ": " + nf.format(s.needBytes) else "") +
            (s.serverPct?.let { "\n" + getString(R.string.label_server_pct) + ": $it%" } ?: "")
        progress.setProgressCompat(if (s.running && s.state != "idle") s.pct else 100, true)
        device.text = getString(R.string.label_device) + ": " + s.me +
            "\n" + getString(R.string.label_server) + ": " + SyncEngine.serverId() +
            (s.address.let { if (it.isNotEmpty()) "\n$it" else "" })
    }

    private class RecentAdapter : RecyclerView.Adapter<RecentAdapter.VH>() {
        private var items = listOf(Triple("", "", ""))
        fun set(items: List<Triple<String, String, String>>) {
            this.items = items.ifEmpty { listOf(Triple("", "", "")) }
            notifyDataSetChanged()
        }
        class VH(v: View) : RecyclerView.ViewHolder(v) {
            val whenT: TextView = v.findViewById(R.id.when_text)
            val what: TextView = v.findViewById(R.id.what)
        }
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int) = VH(
            LayoutInflater.from(parent.context).inflate(R.layout.item_recent, parent, false)
        )
        override fun onBindViewHolder(holder: VH, position: Int) {
            val (time, what, path) = items[position]
            holder.whenT.text = time
            holder.what.text = "$what  $path"
        }
        override fun getItemCount() = items.size
    }
}
