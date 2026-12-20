package dev.digonto.sync

import android.content.Context
import android.os.Environment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Starts the bundled Syncthing engine (libsyncthing.so) and keeps it running,
 * like the systemd user unit / LaunchAgent on the desktop:
 *  - serve --no-browser --no-restart --home=<filesDir>/st
 *  - private mode: no global discovery, no relays, no NAT (set in SyncEngine.configure)
 *  - restarted by the SyncService watchdog when it stops
 */
object EngineStarter {

    @Volatile private var process: Process? = null
    @Volatile private var stopping = false

    /** Called from the activities: make sure the engine is up and the foreground service runs. */
    fun start(context: Context) {
        stopping = false
        SyncEngine.load(context)
        SyncService.start(context)
        ensure(context)
    }

    /** Pause = stop the engine process; the service stays (notification says paused). */
    fun pause(on: Boolean, context: Context) {
        if (on) {
            stopping = true
            killProcess()
        } else {
            stopping = false
            ensure(context)
        }
    }

    /** Kill the engine and the service (the "Stop" button). */
    fun shutdown(context: Context) {
        stopping = true
        killProcess()
        SyncService.stop(context)
    }

    private fun killProcess() {
        try { process?.destroy() } catch (e: Exception) { }
        process = null
    }

    /** Start the engine if it is not answering on the GUI port. */
    fun ensure(context: Context) {
        if (stopping) return
        if (SyncEngine.running(context)) return
        try {
            process = spawn(context)
        } catch (e: Exception) {
            process = null
        }
    }

    private fun syncHome(context: Context): File {
        val f = context.filesDir.resolve("st")
        f.mkdirs()
        return f
    }

    /** Launch the bundled engine binary. Returns the running Process. */
    private fun spawn(context: Context): Process {
        val libDir = File(context.applicationInfo.nativeLibraryDir)
        val bin = File(libDir, "libsyncthing.so")
        if (!bin.exists() || !bin.canExecute()) {
            // Some devices mount /data oddities; try chmod once, then give up quietly.
            try { bin.setExecutable(true, false) } catch (e: Exception) { }
        }
        if (!bin.exists()) throw EngineStarterError("engine binary missing")

        val env = mapOf(
            "HOME" to context.filesDir.absolutePath,
            "STGUIADDRESS" to SyncEngine.GUI,
            "STGUIAPIKEY" to SyncEngine.apiKey(context, true),
            "STNOUPGRADE" to "1",
            "STNODEFAULTFOLDER" to "1",
            "STTORSERVICE" to "",
        )
        val pb = ProcessBuilder(
            bin.absolutePath, "serve",
            "--no-browser",
            "--no-restart",
            "--home=" + syncHome(context).absolutePath,
        )
        pb.environment().putAll(env)
        pb.redirectErrorStream(true)
        pb.redirectOutput(File(context.filesDir, "engine.log"))
        return pb.start()
    }

    class EngineStarterError(message: String) : Exception(message)
}
