package com.lablens.record

import android.content.Context
import android.util.Log
import androidx.camera.core.CameraSelector
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import java.io.File
import kotlin.coroutines.resume

sealed interface RecordState {
    data object Idle : RecordState
    data class Recording(val startedAtMs: Long) : RecordState
    data object Saving : RecordState
    data class Saved(val file: File) : RecordState
    data class Error(val message: String) : RecordState
}

/**
 * 录制控制器：CameraX VideoCapture + Recorder，1080p30 带麦克风音轨。
 *
 * 与 RokidVideo 的差异：本应用只负责「录一段用于上传的实验过程」，
 * 不写 IMU、不做多会话管理，录完直接把文件交给上传器。
 */
class RecordController(
    private val context: Context,
    private val lifecycleOwner: LifecycleOwner
) {
    companion object {
        private const val TAG = "LabLensRecord"
    }

    private val _state = MutableStateFlow<RecordState>(RecordState.Idle)
    val state: StateFlow<RecordState> = _state

    private var capture: VideoCapture<Recorder>? = null
    private var recording: Recording? = null
    private var currentFile: File? = null

    suspend fun start(): Boolean {
        if (_state.value !is RecordState.Idle) return false
        return try {
            val provider = awaitProvider() ?: run {
                _state.value = RecordState.Error("相机不可用")
                return false
            }
            provider.unbindAll()

            val recorder = Recorder.Builder()
                .setQualitySelector(QualitySelector.from(Quality.FHD))
                .build()
            val videoCapture = VideoCapture.Builder(recorder).build()
            provider.bindToLifecycle(
                lifecycleOwner,
                CameraSelector.DEFAULT_BACK_CAMERA,
                videoCapture
            )
            capture = videoCapture

            val dir = File(context.filesDir, "recordings").apply { mkdirs() }
            val file = File(dir, "lab_${System.currentTimeMillis()}.mp4")
            currentFile = file

            val pending = videoCapture.output
                .prepareRecording(context, FileOutputOptions.Builder(file).build())
                .withAudioEnabled()

            recording = pending.start(ContextCompat.getMainExecutor(context)) { event ->
                handleEvent(event)
            }
            _state.value = RecordState.Recording(System.currentTimeMillis())
            Log.i(TAG, "recording -> ${file.absolutePath}")
            true
        } catch (e: Exception) {
            Log.e(TAG, "start failed", e)
            _state.value = RecordState.Error("启动失败：${e.message}")
            false
        }
    }

    fun stop() {
        val active = recording ?: return
        _state.value = RecordState.Saving
        runCatching { active.stop() }.onFailure { e ->
            Log.e(TAG, "stop failed", e)
            recording = null
            _state.value = RecordState.Error("停止失败：${e.message}")
        }
    }

    /** 上传完成后调用，回到待机状态，允许录下一段 */
    fun reset() {
        if (_state.value is RecordState.Saved || _state.value is RecordState.Error) {
            _state.value = RecordState.Idle
        }
    }

    /** 把 CameraX 的数字错误码翻译成可读原因，方便真机排查 */
    private fun describeError(code: Int): String = when (code) {
        VideoRecordEvent.Finalize.ERROR_SOURCE_INACTIVE -> "相机被中断（屏幕熄灭或切到后台）"
        VideoRecordEvent.Finalize.ERROR_ENCODING_FAILED -> "视频编码失败"
        VideoRecordEvent.Finalize.ERROR_INSUFFICIENT_STORAGE -> "存储空间不足"
        VideoRecordEvent.Finalize.ERROR_FILE_SIZE_LIMIT_REACHED -> "文件超过大小上限"
        VideoRecordEvent.Finalize.ERROR_INVALID_OUTPUT_OPTIONS -> "输出参数不合法"
        VideoRecordEvent.Finalize.ERROR_RECORDER_ERROR -> "录制器内部错误"
        VideoRecordEvent.Finalize.ERROR_NO_VALID_DATA -> "没有录到有效画面"
        10 -> "录制对象被系统回收"
        else -> "未知错误（$code）"
    }

    private fun handleEvent(event: VideoRecordEvent) {
        if (event is VideoRecordEvent.Finalize) {
            recording = null
            val file = currentFile
            if (event.hasError() || file == null || !file.exists() || file.length() == 0L) {
                _state.value = RecordState.Error("录制失败：${describeError(event.error)}")
                return
            }
            Log.i(TAG, "saved ${file.absolutePath} ${file.length()}B")
            _state.value = RecordState.Saved(file)
        }
    }

    private suspend fun awaitProvider(): ProcessCameraProvider? =
        suspendCancellableCoroutine { cont ->
            val future = ProcessCameraProvider.getInstance(context)
            future.addListener({
                val provider = runCatching { future.get() }.getOrNull()
                if (cont.isActive) cont.resume(provider)
            }, ContextCompat.getMainExecutor(context))
        }
}
