"""处理流水线：抽音频 -> 转写 -> 抽帧 -> 结构化。

以 asyncio 任务方式运行，全程通过 store 更新进度，前端用 SSE 订阅。
"""

import asyncio
import logging
from pathlib import Path

from . import asr, media, structure, store
from .config import FRAME_DIR, UPLOAD_DIR

logger = logging.getLogger(__name__)

MAX_FRAMES = 8


async def run(task_id: str) -> None:
    task = store.get_task(task_id)
    if task is None:
        return

    video = UPLOAD_DIR / f"{task_id}.mp4"
    try:
        store.update_task(task_id, status="transcribing", progress=10, error=None)

        duration = await asyncio.to_thread(media.video_duration, video)
        store.update_task(task_id, progress=20, duration=duration)

        segments = await asyncio.to_thread(asr.transcribe, video)
        store.update_task(task_id, progress=60, transcript=segments)

        store.update_task(task_id, status="structuring", progress=70)
        report = await asyncio.to_thread(structure.structure, segments)

        # 为步骤抽关键帧，均匀取样，最多 MAX_FRAMES 张
        steps = report.get("steps", [])
        frame_map = await _extract_step_frames(task_id, video, steps, duration)
        for step in steps:
            key = f"{step.get('start', 0):.2f}"
            if key in frame_map:
                step["frame"] = frame_map[key]

        store.update_task(task_id, status="done", progress=100, report=report)
        logger.info("任务完成: %s", task_id)
    except Exception as exc:
        logger.exception("任务处理失败: %s", task_id)
        store.update_task(task_id, status="failed", progress=0, error=str(exc))


async def _extract_step_frames(
    task_id: str, video: Path, steps: list[dict], duration: float
) -> dict[str, str]:
    """按步骤时间点抽帧，返回 {秒数字符串: 相对 URL}。"""
    if not steps:
        return {}

    # 步骤过多时均匀取样，避免抽几十张图拖慢处理
    if len(steps) > MAX_FRAMES:
        stride = len(steps) / MAX_FRAMES
        picked = [steps[int(i * stride)] for i in range(MAX_FRAMES)]
    else:
        picked = steps

    out_dir = FRAME_DIR / task_id
    out_dir.mkdir(parents=True, exist_ok=True)

    result: dict[str, str] = {}
    for idx, step in enumerate(picked):
        ts = float(step.get("start", 0))
        if duration > 0 and ts > duration:
            continue
        name = f"step_{idx:02d}.jpg"
        ok = await asyncio.to_thread(media.extract_frame, video, ts, out_dir / name)
        if ok:
            result[f"{ts:.2f}"] = f"/files/frames/{task_id}/{name}"
    return result


def to_markdown(task: dict) -> str:
    """把任务渲染成 Markdown，时间戳以 #t= 形式链接到视频。"""
    report = task.get("report") or {}
    video_url = f"/files/uploads/{task['id']}.mp4"
    duration = task.get("duration") or 0

    lines = [f"# {report.get('title', '未命名实验')}", ""]
    lines.append(f"> 录制时长 {_fmt_ts(duration)} · 任务 `{task['id']}`")
    lines.append("")

    materials = report.get("materials") or []
    if materials:
        lines.append("## 材料与试剂")
        lines.extend(f"- {m}" for m in materials)
        lines.append("")

    steps = report.get("steps") or []
    if steps:
        lines.append("## 操作步骤")
        lines.append("")
        lines.append("| 时间 | 操作 |")
        lines.append("|---|---|")
        for step in steps:
            ts = float(step.get("start", 0))
            lines.append(
                f"| [{_fmt_ts(ts)}]({video_url}#t={ts:.1f}) | {step.get('action', '')} |"
            )
        lines.append("")

    cautions = report.get("cautions") or []
    if cautions:
        lines.append("## 避坑清单")
        for item in cautions:
            ts = float(item.get("start", 0))
            lines.append(
                f"- \"{item.get('text', '')}\" — [{_fmt_ts(ts)}]({video_url}#t={ts:.1f})"
            )
        lines.append("")

    anomalies = report.get("anomalies") or []
    if anomalies:
        lines.append("## 异常记录")
        for item in anomalies:
            ts = float(item.get("start", 0))
            lines.append(
                f"- {item.get('text', '')} — [{_fmt_ts(ts)}]({video_url}#t={ts:.1f})"
            )
        lines.append("")

    return "\n".join(lines)


def _fmt_ts(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
