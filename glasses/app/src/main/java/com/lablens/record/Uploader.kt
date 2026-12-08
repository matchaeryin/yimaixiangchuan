package com.lablens.record

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/**
 * 分片上传：创建任务 -> 逐片 POST -> 通知服务端合并。
 *
 * 用 HttpURLConnection 而非 OkHttp，避免为一个功能引入额外依赖。
 */
object Uploader {
    private const val CHUNK_BYTES = 4 * 1024 * 1024
    private const val TIMEOUT_MS = 30_000

    suspend fun upload(
        file: File,
        title: String,
        baseUrl: String,
        onProgress: (Int) -> Unit
    ): String = withContext(Dispatchers.IO) {
        val taskId = createTask(baseUrl, title)
        val total = ((file.length() + CHUNK_BYTES - 1) / CHUNK_BYTES).toInt()
        val buffer = ByteArray(CHUNK_BYTES)

        file.inputStream().use { input ->
            for (index in 0 until total) {
                var read = 0
                while (read < buffer.size) {
                    val n = input.read(buffer, read, buffer.size - read)
                    if (n < 0) break
                    read += n
                }
                if (read == 0) break
                val chunk = if (read == buffer.size) buffer else buffer.copyOf(read)
                postBytes("$baseUrl/api/tasks/$taskId/chunks/$index", chunk)
                onProgress(((index + 1) * 100) / total)
            }
        }

        postJson("$baseUrl/api/tasks/$taskId/complete", """{"chunk_count":$total}""")
        taskId
    }

    private fun createTask(baseUrl: String, title: String): String {
        val body = JSONObject().put("title", title).toString()
        val response = postJson("$baseUrl/api/tasks", body)
        return JSONObject(response).getString("id")
    }

    private fun postJson(url: String, body: String): String {
        val conn = open(url)
        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
        return readResponse(conn)
    }

    private fun postBytes(url: String, data: ByteArray): String {
        val conn = open(url)
        conn.setRequestProperty("Content-Type", "application/octet-stream")
        conn.setFixedLengthStreamingMode(data.size)
        conn.outputStream.use { it.write(data) }
        return readResponse(conn)
    }

    private fun open(url: String): HttpURLConnection =
        (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = TIMEOUT_MS
            readTimeout = TIMEOUT_MS
            doOutput = true
        }

    private fun readResponse(conn: HttpURLConnection): String {
        val code = conn.responseCode
        val stream = if (code in 200..299) conn.inputStream else conn.errorStream
        val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
        conn.disconnect()
        if (code !in 200..299) {
            throw IllegalStateException("HTTP $code: ${text.take(200)}")
        }
        return text
    }
}
