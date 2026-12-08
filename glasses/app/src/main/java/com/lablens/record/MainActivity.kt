package com.lablens.record

import android.Manifest
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** 单次录制上限：10 分钟 */
private const val MAX_SECONDS = 600L

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // 录制期间必须保持屏幕常亮：眼镜默认约 10 秒息屏，屏幕一灭 Activity 进入 STOPPED，
        // CameraX 会自动解绑相机，录制随即以 ERROR_SOURCE_INACTIVE(4) 失败
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                LabLensScreen()
            }
        }
    }
}

@Composable
private fun LabLensScreen() {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val scope = rememberCoroutineScope()
    val controller = remember { RecordController(context, lifecycleOwner) }
    val state by controller.state.collectAsStateWithLifecycle()

    var elapsed by remember { mutableLongStateOf(0L) }
    var progress by remember { mutableIntStateOf(-1) }
    var syncedId by remember { mutableStateOf<String?>(null) }
    var uploadError by remember { mutableStateOf<String?>(null) }
    var permissionGranted by remember { mutableStateOf(false) }

    val permissions = remember {
        arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
    }
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { result ->
        permissionGranted = result[Manifest.permission.CAMERA] == true &&
            result[Manifest.permission.RECORD_AUDIO] == true
    }

    LaunchedEffect(Unit) {
        permissionLauncher.launch(permissions)
    }

    // 录制计时，到 10 分钟自动停止
    LaunchedEffect(state) {
        val recording = state as? RecordState.Recording ?: return@LaunchedEffect
        elapsed = 0
        while (true) {
            elapsed = (System.currentTimeMillis() - recording.startedAtMs) / 1000
            if (elapsed >= MAX_SECONDS) {
                controller.stop()
                break
            }
            delay(500)
        }
    }

    // 录制完成后自动上传
    LaunchedEffect(state) {
        val saved = state as? RecordState.Saved ?: return@LaunchedEffect
        progress = 0
        uploadError = null
        syncedId = null
        try {
            val id = Uploader.upload(
                file = saved.file,
                title = "实验记录",
                baseUrl = BuildConfig.SERVER_BASE_URL
            ) { value -> progress = value }
            syncedId = id
            progress = 100
            saved.file.delete()
        } catch (e: Exception) {
            uploadError = e.message ?: "上传失败"
        }
    }

    // 同步成功后停留 5 秒，自动回到待机
    LaunchedEffect(syncedId) {
        if (syncedId == null) return@LaunchedEffect
        delay(5000)
        controller.reset()
        syncedId = null
        progress = -1
    }

    val busy = state is RecordState.Saving || (progress in 0..99) || syncedId != null

    val onTap: () -> Unit = {
        when {
            !permissionGranted -> permissionLauncher.launch(permissions)
            state is RecordState.Idle -> scope.launch { controller.start() }
            state is RecordState.Recording -> controller.stop()
            state is RecordState.Error -> controller.reset()
        }
    }

    val focusRequester = remember { FocusRequester() }
    LaunchedEffect(Unit) { focusRequester.requestFocus() }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
            .focusRequester(focusRequester)
            .focusable()
            .onKeyEvent { event ->
                if (event.type == KeyEventType.KeyDown &&
                    (event.key == Key.Enter || event.key == Key.DirectionCenter)
                ) {
                    if (!busy) onTap()
                    true
                } else {
                    false
                }
            }
            .clickable(enabled = !busy) { onTap() }
    ) {
        val recording = state as? RecordState.Recording

        // 录制刚开始时在中间短暂提示，2 秒后淡出，避免长期遮挡眼镜视野
        var showCenterRec by remember { mutableStateOf(false) }
        LaunchedEffect(recording) {
            if (recording == null) {
                showCenterRec = false
            } else {
                showCenterRec = true
                delay(2000)
                showCenterRec = false
            }
        }
        val centerAlpha by animateFloatAsState(
            targetValue = if (showCenterRec) 1f else 0f,
            animationSpec = tween(700)
        )

        if (recording != null) {
            // 录制中：中间不显示任何内容，只在右上角留一个小提示
            RecordingBadge(
                elapsed = elapsed,
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .padding(top = 88.dp, end = 20.dp)
            )
            if (centerAlpha > 0.02f) {
                Text(
                    text = "REC " + fmtTime(elapsed),
                    color = Color(0xFFF04438),
                    fontSize = 32.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier
                        .align(Alignment.Center)
                        .alpha(centerAlpha)
                )
            }
        } else {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(top = 80.dp, bottom = 96.dp, start = 32.dp, end = 32.dp),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                Text(
                    text = "一脉相传",
                    color = Color(0xFF2DD4BF),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 3.sp
                )
                Spacer(Modifier.height(28.dp))

                when {
                    uploadError != null -> {
                        Text("同步失败", color = Color(0xFFF04438), fontSize = 24.sp)
                        Spacer(Modifier.height(10.dp))
                        Text(
                            text = uploadError ?: "",
                            color = Color(0xFFFDA29B),
                            fontSize = 13.sp,
                            textAlign = TextAlign.Center
                        )
                        Spacer(Modifier.height(14.dp))
                        Text("点击重试", color = Color(0xFF667085), fontSize = 12.sp)
                    }

                    syncedId != null -> {
                        Text("已同步", color = Color(0xFF2DD4BF), fontSize = 26.sp)
                        Spacer(Modifier.height(8.dp))
                        Text("任务 $syncedId", color = Color(0xFF98A2B3), fontSize = 12.sp)
                    }

                    progress in 0..99 -> {
                        Text("上传中 $progress%", color = Color.White, fontSize = 24.sp)
                        Spacer(Modifier.height(16.dp))
                        Box(
                            Modifier
                                .width(220.dp)
                                .height(4.dp)
                                .background(Color(0xFF1D2939))
                        ) {
                            Box(
                                Modifier
                                    .fillMaxHeight()
                                    .fillMaxWidth((progress.coerceIn(0, 100)) / 100f)
                                    .background(Color(0xFF2DD4BF))
                            )
                        }
                    }

                    state is RecordState.Saving -> {
                        Text("保存中", color = Color.White, fontSize = 24.sp)
                    }

                    state is RecordState.Error -> {
                        Text(
                            text = (state as RecordState.Error).message,
                            color = Color(0xFFF04438),
                            fontSize = 15.sp,
                            textAlign = TextAlign.Center
                        )
                        Spacer(Modifier.height(12.dp))
                        Text("点击重置", color = Color(0xFF667085), fontSize = 12.sp)
                    }

                    else -> {
                        Text("点击开始录制", color = Color.White, fontSize = 24.sp)
                        Spacer(Modifier.height(10.dp))
                        Text("最长 10 分钟", color = Color(0xFF667085), fontSize = 13.sp)
                    }
                }
            }

            Text(
                text = BuildConfig.SERVER_BASE_URL,
                color = Color(0xFF344054),
                fontSize = 11.sp,
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(bottom = 36.dp)
            )
        }
    }
}

/** 录制中的边缘提示：右上角小胶囊，红点缓慢脉冲 + 计时，尽量不干扰视线 */
@Composable
private fun RecordingBadge(elapsed: Long, modifier: Modifier = Modifier) {
    val pulse by rememberInfiniteTransition().animateFloat(
        initialValue = 1f,
        targetValue = 0.25f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse)
    )
    Row(
        modifier = modifier
            .background(Color(0x8C000000), RoundedCornerShape(99.dp))
            .padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            Modifier
                .size(8.dp)
                .alpha(pulse)
                .background(Color(0xFFF04438), CircleShape)
        )
        Spacer(Modifier.width(6.dp))
        Text(
            text = fmtTime(elapsed),
            color = Color(0xFFE6EDF3),
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium
        )
    }
}

private fun fmtTime(sec: Long): String {
    val m = sec / 60
    val s = sec % 60
    return "%02d:%02d".format(m, s)
}
