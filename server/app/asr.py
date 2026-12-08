"""语音转写：腾讯混元 ASR（默认）或本地 faster-whisper。

混元 ASR 只接受公网可访问的音频 URL，因此流程是：
    抽 MP3 -> 落到 data/audio -> 用 PUBLIC_BASE 拼出公网 URL -> 提交异步任务 -> 轮询

服务器只有 2 核 1.9GB 内存，本地 Whisper 处理 10 分钟音频会非常慢且可能 OOM，
whisper 仅作为无外网时的备选。
"""

import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import media
from .config import (
    ASR_PROVIDER,
    AUDIO_DIR,
    HY_ASR_API_KEY,
    HY_ASR_BASE_URL,
    HY_ASR_MODEL,
    PUBLIC_BASE,
    WHISPER_COMPUTE,
    WHISPER_DEVICE,
    WHISPER_MODEL,
)

logger = logging.getLogger(__name__)

POLL_INTERVAL_SEC = 3
POLL_MAX_TIMES = 100  # 最多约 5 分钟

_model: Any = None
_model_lock = threading.Lock()


def transcribe(video_path: Path) -> list[dict[str, Any]]:
    """把视频语音转成带时间戳的片段列表。

    每项形如 {"start": 12.3, "end": 15.8, "text": "现在加入五毫升缓冲液"}。
    """
    if ASR_PROVIDER == "whisper":
        return _transcribe_whisper(video_path)
    return _transcribe_hy(video_path)


# ------------------------------------------------------------ 腾讯混元 ASR


def _transcribe_hy(video_path: Path) -> list[dict[str, Any]]:
    import requests

    if not HY_ASR_API_KEY:
        raise RuntimeError("未配置 HY_ASR_API_KEY")

    audio_path = AUDIO_DIR / f"{video_path.stem}.mp3"
    media.extract_audio_mp3(video_path, audio_path, bitrate_kbps=32)

    audio_url = f"{PUBLIC_BASE.rstrip('/')}/files/audio/{audio_path.name}"
    headers = {
        "Authorization": f"Bearer {HY_ASR_API_KEY}",
        "Content-Type": "application/json",
    }
    body = {"model": HY_ASR_MODEL, "input_url": audio_url}

    logger.info("提交混元 ASR：%s", audio_url)
    resp = requests.post(
        f"{HY_ASR_BASE_URL.rstrip('/')}/v1/wand/asrproxy/async_create",
        json=body, headers=headers, timeout=60,
    )
    resp.raise_for_status()
    created = resp.json()
    task_id = created.get("id") or created.get("task_id")
    if not task_id:
        raise RuntimeError(f"混元 ASR 未返回任务 id：{created}")

    for _ in range(POLL_MAX_TIMES):
        time.sleep(POLL_INTERVAL_SEC)
        poll = requests.get(
            f"{HY_ASR_BASE_URL.rstrip('/')}/v1/wand/asrproxy/tasks/{task_id}",
            headers=headers, timeout=60,
        )
        poll.raise_for_status()
        payload = poll.json()

        if _is_failed(payload):
            raise RuntimeError(f"混元 ASR 识别失败：{payload}")

        if _is_finished(payload):
            duration_ms = int((payload.get("output") or {}).get("duration_ms") or 0)
            result = _extract_sentences(payload, duration_ms)
            actual = result[-1]["end"] if result else duration_ms / 1000
            logger.info("混元 ASR 完成：%d 段，覆盖到 %.1fs", len(result), actual)
            audio_path.unlink(missing_ok=True)
            return result

    raise RuntimeError("混元 ASR 超时（约 5 分钟）")


def _is_failed(payload: dict[str, Any]) -> bool:
    status = str(payload.get("status") or payload.get("state") or "").lower()
    if status in ("failed", "error", "cancelled"):
        return True
    return bool(payload.get("error"))


def _is_finished(payload: dict[str, Any]) -> bool:
    status = str(payload.get("status") or payload.get("state") or "").lower()
    if status in ("succeeded", "success", "completed", "done"):
        return True
    output = payload.get("output") or {}
    # 实测没有显式状态字段，用 subtitle_url / duration_ms 判断已产出结果
    if output.get("subtitle_url"):
        return True
    if int(output.get("duration_ms") or 0) > 0:
        return True
    sentences = output.get("sentences")
    return isinstance(sentences, list) and len(sentences) > 0


def _extract_sentences(payload: dict[str, Any], duration_ms: int) -> list[dict[str, Any]]:
    output = payload.get("output") or {}
    items = output.get("sentences") or []

    if isinstance(items, list) and items:
        # 情况一：对象数组，可能带时间戳（字段名不统一，逐个兜底）
        if isinstance(items[0], dict):
            result: list[dict[str, Any]] = []
            for item in items:
                text = (item.get("text") or item.get("sentence") or item.get("content") or "").strip()
                if not text:
                    continue
                start = _to_seconds(item, ("start", "start_time", "start_ms", "begin", "begin_time"))
                end = _to_seconds(item, ("end", "end_time", "end_ms", "stop", "end_time_ms"))
                result.append({"start": start, "end": end, "text": text})
            if any(s["start"] > 0 for s in result):
                return result
            return _spread_by_length([s["text"] for s in result], duration_ms)

        # 情况二：字符串数组，无时间戳，按字符数比例分配
        texts = [str(t).strip() for t in items if str(t).strip()]
        return _spread_by_length(texts, duration_ms)

    # 情况三（实测路径）：混元返回 subtitle_url 指向 SRT，时间戳在里面
    subtitle_url = output.get("subtitle_url")
    if subtitle_url:
        try:
            return _fetch_srt(str(subtitle_url))
        except Exception as exc:
            logger.warning("下载字幕失败：%s", exc)

    return []


def _fetch_srt(url: str) -> list[dict[str, Any]]:
    import requests

    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    segments = _parse_srt(resp.text)
    logger.info("从字幕文件解析出 %d 段", len(segments))
    return segments


def _parse_srt(content: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 2:
            continue
        time_line = None
        text_lines: list[str] = []
        for line in lines:
            if "-->" in line:
                time_line = line
            elif time_line is not None:
                text_lines.append(line)
        if not time_line or not text_lines:
            continue
        start, end = _parse_srt_time(time_line)
        result.append(
            {
                "start": start,
                "end": end,
                "text": "".join(text_lines).strip(),
            }
        )
    return result


def _parse_srt_time(line: str) -> tuple[float, float]:
    match = re.search(
        r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})",
        line,
    )
    if not match:
        return 0.0, 0.0
    g = [int(x) for x in match.groups()]
    start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
    end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
    return round(start, 2), round(end, 2)


def _to_seconds(item: dict[str, Any], keys: tuple[str, ...]) -> float:
    for key in keys:
        value = item.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        # 同名字段可能是毫秒：绝对值大于 10000 且以 ms 命名或明显过大时换算
        if "ms" in key or number > 10_000:
            number /= 1000
        return round(number, 2)
    return 0.0


def _spread_by_length(texts: list[str], duration_ms: int) -> list[dict[str, Any]]:
    """无时间戳时按字符数比例估算，保证文档仍有可用时间轴。

    这是近似值，不是真实对齐；答辩时应说明该降级行为。
    """
    if not texts:
        return []
    total_seconds = duration_ms / 1000 if duration_ms > 0 else 0.0
    if total_seconds <= 0:
        return [{"start": 0.0, "end": 0.0, "text": t} for t in texts]

    total_chars = sum(len(t) for t in texts) or 1
    cursor = 0.0
    result = []
    for text in texts:
        span = total_seconds * len(text) / total_chars
        result.append(
            {
                "start": round(cursor, 2),
                "end": round(cursor + span, 2),
                "text": text,
            }
        )
        cursor += span
    logger.info("混元 ASR 未返回时间戳，已按字符比例估算")
    return result


# ------------------------------------------------------------- 本地 whisper


def _get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from faster_whisper import WhisperModel

                logger.info(
                    "加载 whisper 模型: %s (%s/%s)",
                    WHISPER_MODEL, WHISPER_DEVICE, WHISPER_COMPUTE,
                )
                _model = WhisperModel(
                    WHISPER_MODEL,
                    device=WHISPER_DEVICE,
                    compute_type=WHISPER_COMPUTE,
                )
    return _model


def _transcribe_whisper(video_path: Path) -> list[dict[str, Any]]:
    audio_path = AUDIO_DIR / f"{video_path.stem}.wav"
    media.extract_audio(video_path, audio_path)

    model = _get_model()
    segments, info = model.transcribe(
        str(audio_path),
        language="zh",
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
    )

    result: list[dict[str, Any]] = []
    for seg in segments:
        text = seg.text.strip()
        if text:
            result.append(
                {
                    "start": round(seg.start, 2),
                    "end": round(seg.end, 2),
                    "text": text,
                }
            )
    logger.info("whisper 完成：%d 段，时长 %.1fs", len(result), info.duration)
    return result
