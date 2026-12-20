package dev.digonto.sync

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.security.SecureRandom
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * The engine part, mirroring synckit/core.py from the desktop repo:
 *  - join: fetch the server's CA over plain HTTP, then read client.sh over HTTPS checked with that CA
 *  - engine: talk to the Syncthing REST API on 127.0.0.1:8384
 *  - configure: private mode, the home server device, the DigontoSync folder
 */
object SyncEngine {

    const val GUI = "127.0.0.1:8384"
    const val FOLDER_ID = "digonto-sync"
    const val SERVER_NAME = "digonto-home"
    private val IGNORES = JSONArray().apply {
        put("(?d).DS_Store"); put("(?d)._*"); put("(?d)Thumbs.db"); put("(?d)desktop.ini")
        put(".Trash-*"); put("(?d).~lock.*#"); put("~$*")
    }

    data class JoinInfo(
        val id: String,        // the server's device ID
        val host: String,      // address we joined through
        val lan: String,
        val vpn: String,
    )

    data class Status(
        val joined: Boolean = false,
        val running: Boolean = false,
        val connected: Boolean = false,
        val paused: Boolean = false,
        val address: String = "",
        val state: String = "",
        val me: String = "",
        val files: Long = 0,
        val bytes: Long = 0,
        val needFiles: Long = 0,
        val needBytes: Long = 0,
        val pct: Int = 0,
        val serverPct: Int? = null,
        val errors: Int = 0,
    )

    class EngineError(message: String) : Exception(message)

    // ---------------------------------------------------------------- settings (like digonto-sync.json)
    @Volatile private var settings: JSONObject = JSONObject()

    fun load(context: Context) {
        val f = context.filesDir.resolve("digonto-sync.json")
        settings = try {
            JSONObject(f.readText())
        } catch (e: Exception) {
            JSONObject()
        }
    }

    fun save(context: Context) {
        context.filesDir.resolve("digonto-sync.json").writeText(settings.toString(2))
    }

    fun server(): String = settings.optString("server", "")
    fun serverId(): String = settings.optString("server_id", "")
    fun joined(): Boolean = settings.optBoolean("joined", false)

    fun apiKey(context: Context, create: Boolean): String {
        val f = context.filesDir.resolve("apikey")
        try {
            val k = f.readText().trim()
            if (k.length >= 32) return k
        } catch (e: Exception) { }
        if (!create) return ""
        val alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
        val rnd = SecureRandom()
        val key = StringBuilder(32)
        repeat(32) { key.append(alphabet[rnd.nextInt(alphabet.length)]) }
        f.writeText(key.toString())
        return key.toString()
    }

    // ---------------------------------------------------------------- join (like join_info + parse_join)
    private fun fetch(url: String, timeoutSec: Int = 6): ByteArray {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = timeoutSec * 1000
            readTimeout = timeoutSec * 1000
            setRequestProperty("User-Agent", "DigontoSync/1")
        }
        return try {
            conn.inputStream.use { it.readBytes() }
        } finally {
            conn.disconnect()
        }
    }

    private fun fetchHttpsCa(url: String, caFile: java.io.File, timeoutSec: Int = 6): ByteArray {
        val tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        val ks = java.security.KeyStore.getInstance(java.security.KeyStore.getDefaultType())
        ks.load(null, null)
        val ins = caFile.inputStream().buffered()
        val factory = java.security.certificateFactory.CertificateFactory.getInstance("X.509")
        while (true) {
            val cert = try { factory.generateCertificate(ins) } catch (e: java.io.EOFException) { break }
            ks.setCertificateEntry("ca-${ks.aliases().asIterator().asSequence().count()}", cert)
        }
        tmf.init(ks)
        val tm = tmf.trustManagers.filterIsInstance<X509TrustManager>().firstOrNull()
            ?: throw EngineError("bad CA")
        val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), null) }
        val conn = (URL(url).openConnection() as HttpsURLConnection).apply {
            sslSocketFactory = ctx.socketFactory
            connectTimeout = timeoutSec * 1000
            readTimeout = timeoutSec * 1000
            setRequestProperty("User-Agent", "DigontoSync/1")
        }
        return try {
            conn.inputStream.use { it.readBytes() }
        } finally {
            conn.disconnect()
        }
    }

    private val idPattern = Regex("^[A-Z0-9]{7}(-[A-Z0-9]{7}){7}$")
    private val hostPattern = Regex("^[A-Za-z0-9.\\-]+$")

    suspend fun joinInfo(server: String, context: Context): JoinInfo = withContext(Dispatchers.IO) {
        val hosts = if (server.isBlank()) listOf("192.168.2.100", "10.8.0.10") else listOf(server.trim())
        var last: Exception? = null
        for (h in hosts) {
            if (!hostPattern.matches(h)) throw EngineError("Server address: an IP address like 192.168.2.100")
            try {
                val ca = fetch("http://$h/digonto-ca.crt", 4)
                if (String(ca).contains("BEGIN CERTIFICATE").not()) throw EngineError("no certificate")
                val caFile = context.filesDir.resolve("digonto-ca.crt").also { it.writeBytes(ca) }
                val script = String(fetchHttpsCa("https://$h:8090/get/client.sh", caFile))
                val v = JSONObject()
                for (k in listOf("SERVER_ID", "SERVER_ADDRS", "SERVER_LAN", "SERVER_VPN")) {
                    val m = Regex("^$k=\"([^\"]*)\"", RegexOption.MULTILINE).find(script)
                    v.put(k, m?.groupValues?.get(1) ?: "")
                }
                val id = v.optString("SERVER_ID")
                if (idPattern.matches(id).not())
                    throw EngineError("The server did not send a valid Digonto Sync ID (is Digonto Sync installed on it?)")
                return@withContext JoinInfo(id, h, v.optString("SERVER_LAN"), v.optString("SERVER_VPN"))
            } catch (e: Exception) {
                last = e
            }
        }
        throw EngineError("Could not reach the home server.\nAt home: is it on? Away: is Digonto VPN connected?\n(${last?.message})")
    }

    // ---------------------------------------------------------------- Syncthing REST API (like api())
    private fun api(method: String, path: String, body: Any? = null, timeoutSec: Int = 8, key: String = ""): JSONObject {
        val conn = (URL("http://$GUI$path").openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = timeoutSec * 1000
            readTimeout = timeoutSec * 1000
            setRequestProperty("X-API-Key", key)
            setRequestProperty("Content-Type", "application/json")
            doOutput = body != null
        }
        try {
            if (body != null) {
                OutputStreamWriter(conn.outputStream).use { it.write(body.toString()) }
            }
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.use { BufferedReader(InputStreamReader(it)).readText() } ?: ""
            if (code !in 200..299) throw EngineError("engine: $code ${text.take(200)}")
            return if (text.startsWith("{") || text.startsWith("[")) JSONObject(text) else JSONObject().apply { put("raw", text) }
        } catch (e: java.io.IOException) {
            throw EngineError("engine not running (${e.message})")
        } finally {
            conn.disconnect()
        }
    }

    fun running(context: Context): Boolean = try {
        api("GET", "/rest/system/ping", timeoutSec = 2, key = apiKey(context, false))
        true
    } catch (e: EngineError) {
        false
    }

    fun myId(context: Context): String =
        try { api("GET", "/rest/system/ping", timeoutSec = 2, key = apiKey(context, false)).optString("id", "") }
        catch (e: Exception) { "" }

    // ---------------------------------------------------------------- configure (like configure())
    suspend fun configure(join: JoinInfo, context: Context): Pair<String, String> = withContext(Dispatchers.IO) {
        val key = apiKey(context, true)
        api("PATCH", "/rest/config/options", JSONObject().apply {
            put("globalAnnounceEnabled", false)
            put("relaysEnabled", false)
            put("natEnabled", false)
            put("localAnnounceEnabled", true)
            put("urAccepted", -1)
            put("crashReportingEnabled", false)
            put("autoUpgradeIntervalH", 0)
            put("startBrowser", false)
        }, key = key)
        try { api("DELETE", "/rest/config/folders/default", key = key) } catch (e: EngineError) { }

        val me = myId(context)
        val name = android.os.Build.BRAND.lowercase().replace(" ", "-") + "-" + android.os.Build.MODEL.lowercase().replace(" ", "-")
        try { api("PATCH", "/rest/config/devices/$me", JSONObject().put("name", name), key = key) } catch (e: EngineError) { }

        val addrs = JSONArray().apply {
            put("tcp://${join.lan}:22000")
            put("dynamic")
        }
        try {
            val devices = api("GET", "/rest/config/devices", key = key).optJSONArray("devices") ?: JSONArray()
            for (i in 0 until devices.length()) {
                val d = devices.getJSONObject(i)
                if (d.optString("name") == SERVER_NAME && d.optString("deviceID") != join.id)
                    api("DELETE", "/rest/config/devices/${d.optString("deviceID")}", key = key)
            }
        } catch (e: EngineError) { }
        api("PUT", "/rest/config/devices/${join.id}", JSONObject().apply {
            put("deviceID", join.id)
            put("name", SERVER_NAME)
            put("addresses", addrs)
            put("autoAcceptFolders", true)
            put("compression", "metadata")
        }, key = key)

        val folder = android.os.Environment.getExternalStoragePublicDirectory(android.os.Environment.DIRECTORY_DOCUMENTS)
            .resolve("DigontoSync")
        folder.mkdirs()
        api("PUT", "/rest/config/folders/$FOLDER_ID", JSONObject().apply {
            put("id", FOLDER_ID)
            put("label", "DigontoSync")
            put("path", folder.absolutePath)
            put("type", "sendreceive")
            put("fsWatcherEnabled", true)
            put("rescanIntervalS", 3600)
            put("devices", JSONArray().apply { put(JSONObject().put("deviceID", join.id)); put(JSONObject().put("deviceID", me)) })
        }, key = key)
        try {
            val q = "?folder=$FOLDER_ID"
            val conn = URL("http://$GUI/rest/db/ignores$q").openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.setRequestProperty("X-API-Key", key)
            conn.setRequestProperty("Content-Type", "application/json")
            conn.doOutput = true
            OutputStreamWriter(conn.outputStream).use { it.write(JSONObject().put("ignore", IGNORES).toString()) }
            conn.responseCode
            conn.disconnect()
        } catch (e: Exception) { }

        settings.apply {
            put("server", join.host)
            put("server_id", join.id)
            put("lan", join.lan)
            put("vpn", join.vpn)
            put("joined", true)
            put("name", name)
        }
        save(context)
        Pair(me, name)
    }

    // ---------------------------------------------------------------- status (like status())
    suspend fun status(context: Context): Status = withContext(Dispatchers.IO) {
        val s = settings
        val out = Status(joined = s.optBoolean("joined", false))
        if (!out.joined) return@withContext out
        val key = apiKey(context, false)
        if (key.length < 32) return@withContext out
        out.me = try { myId(context) } catch (e: Exception) { "" }
        out.running = out.me.isNotEmpty()
        if (!out.running) return@withContext out

        val sid = s.optString("server_id")
        try {
            val con = api("GET", "/rest/system/connections", key = key)
                .optJSONObject("connections")?.optJSONObject(sid)
            out.connected = con?.optBoolean("connected", false) ?: false
            out.paused = con?.optBoolean("paused", false) ?: false
            out.address = con?.optString("address", "") ?: ""
        } catch (e: EngineError) { }
        try {
            val st = api("GET", "/rest/db/status?folder=$FOLDER_ID", key = key)
            out.state = st.optString("state", "")
            out.files = st.optLong("localFiles", 0)
            out.bytes = st.optLong("localBytes", 0)
            out.needFiles = st.optLong("needFiles", 0)
            out.needBytes = st.optLong("needBytes", 0)
            val total = st.optLong("globalBytes", 0)
            out.pct = if (total == 0L) 100 else (100 * (total - st.optLong("needBytes", 0)) / total).toInt()
        } catch (e: EngineError) { }
        try {
            val comp = api("GET", "/rest/db/completion?device=$sid&folder=$FOLDER_ID", key = key)
            out.serverPct = comp.optInt("completion", 100)
        } catch (e: EngineError) { }
        try {
            val err = api("GET", "/rest/folder/errors?folder=$FOLDER_ID", key = key)
            out.errors = err.optJSONArray("errors")?.length() ?: 0
        } catch (e: EngineError) { }
        out
    }

    suspend fun recent(context: Context, limit: Int = 15): List<Triple<String, String, String>> = withContext(Dispatchers.IO) {
        try {
            val ev = api("GET", "/rest/events/disk?since=0&limit=60&timeout=0", key = apiKey(context, false))
                .optJSONArray("events") ?: JSONArray()
            val out = mutableListOf<Triple<String, String, String>>()
            for (i in ev.length() - 1 downTo 0) {
                val e = ev.getJSONObject(i)
                val d = e.optJSONObject("data") ?: continue
                if (d.optString("folder") != FOLDER_ID) continue
                val action = d.optString("action")
                out.add(Triple(
                    e.optString("time", "").take(19).replace("T", " "),
                    if (action == "modified") "changed" else action,
                    d.optString("path", ""),
                ))
                if (out.size >= limit) break
            }
            out
        } catch (e: EngineError) {
            emptyList()
        }
    }

    suspend fun pause(on: Boolean, context: Context) = withContext(Dispatchers.IO) {
        api("PATCH", "/rest/config/devices/${serverId()}", JSONObject().put("paused", on), key = apiKey(context, false))
    }

    suspend fun rescan(context: Context) = withContext(Dispatchers.IO) {
        api("POST", "/rest/db/scan?folder=$FOLDER_ID", key = apiKey(context, false))
    }

    fun panelUrl(context: Context): String = "https://${server().ifEmpty { "192.168.2.100" }}:8090"
}
