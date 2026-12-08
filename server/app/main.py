"""LabLens 服务端入口。

启动：uvicorn app.main:app --host 0.0.0.0 --port 8010
"""

import asyncio
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import pipeline, store
from .config import AUDIO_DIR, BASE_DIR, FRAME_DIR, MAX_CHUNK_BYTES, UPLOAD_DIR

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="LabLens API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 视频与关键帧静态服务；StaticFiles 原生支持 Range，视频可以拖动
app.mount("/files/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
app.mount("/files/frames", StaticFiles(directory=FRAME_DIR), name="frames")
# 音频必须公网可访问：混元 ASR 通过 URL 回源拉取
app.mount("/files/audio", StaticFiles(directory=AUDIO_DIR), name="audio")

# 保存后台任务引用，避免被 GC 回收
_running: set[asyncio.Task] = set()


class CreateTaskBody(BaseModel):
    title: str = "实验记录"


class UpdateTaskBody(BaseModel):
    title: str | None = None


class UpdateReportBody(BaseModel):
    report: dict[str, Any]


class CompleteBody(BaseModel):
    chunk_count: int
    total_bytes: int | None = None


@app.on_event("startup")
def _startup() -> None:
    store.init_db()
    logger.info("LabLens 启动完成，数据目录已就绪")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "time": time.strftime("%Y-%m-%d %H:%M:%S")}


@app.post("/api/tasks")
def create_task(body: CreateTaskBody) -> dict[str, Any]:
    return store.create_task(body.title.strip() or "实验记录")


@app.get("/api/tasks")
def list_tasks(limit: int = 50) -> list[dict[str, Any]]:
    tasks = store.list_tasks(limit)
    # 列表不返回大字段，减小响应体积
    for t in tasks:
        t.pop("transcript", None)
    return tasks


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str) -> dict[str, Any]:
    task = store.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: str, body: UpdateTaskBody) -> dict[str, Any]:
    if store.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if body.title is not None:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="标题不能为空")
        store.update_task(task_id, title=title)
    return store.get_task(task_id)  # type: ignore[return-value]


@app.patch("/api/tasks/{task_id}/report")
def update_report(task_id: str, body: UpdateReportBody) -> dict[str, str]:
    task = store.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not isinstance(body.report, dict):
        raise HTTPException(status_code=400, detail="report 必须是对象")
    store.update_task(task_id, report=body.report)
    return {"status": "ok"}


@app.post("/api/tasks/{task_id}/chunks/{index}")
async def upload_chunk(task_id: str, index: int, request: Request) -> dict[str, Any]:
    if store.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="分片为空")
    if len(data) > MAX_CHUNK_BYTES:
        raise HTTPException(status_code=413, detail="分片超过 8MB 上限")

    chunk_dir = UPLOAD_DIR / task_id
    chunk_dir.mkdir(parents=True, exist_ok=True)
    (chunk_dir / f"{index:05d}.part").write_bytes(data)

    return {"index": index, "bytes": len(data)}


@app.post("/api/tasks/{task_id}/complete")
async def complete_upload(task_id: str, body: CompleteBody) -> dict[str, Any]:
    task = store.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    chunk_dir = UPLOAD_DIR / task_id
    parts = sorted(chunk_dir.glob("*.part"))
    if len(parts) != body.chunk_count:
        raise HTTPException(
            status_code=400,
            detail=f"分片数量不符：已收到 {len(parts)}，声明 {body.chunk_count}",
        )

    video_path = UPLOAD_DIR / f"{task_id}.mp4"
    with video_path.open("wb") as out:
        for part in parts:
            out.write(part.read_bytes())

    for part in parts:
        part.unlink(missing_ok=True)
    chunk_dir.rmdir()

    size = video_path.stat().st_size
    store.update_task(task_id, status="uploaded", progress=5, video_path=str(video_path))
    logger.info("任务 %s 上传完成，合并 %d 片，%.1fMB", task_id, len(parts), size / 1024 / 1024)

    task_obj = asyncio.create_task(pipeline.run(task_id))
    _running.add(task_obj)
    task_obj.add_done_callback(_running.discard)

    return {"task_id": task_id, "bytes": size, "status": "processing"}


@app.get("/api/tasks/{task_id}/events")
async def task_events(task_id: str) -> StreamingResponse:
    if store.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    async def gen():
        last = ""
        while True:
            task = store.get_task(task_id)
            if task is None:
                break
            payload = json.dumps(
                {
                    "status": task["status"],
                    "progress": task["progress"],
                    "error": task.get("error"),
                },
                ensure_ascii=False,
            )
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            if task["status"] in ("done", "failed"):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/tasks/{task_id}/markdown", response_class=PlainTextResponse)
def export_markdown(task_id: str) -> str:
    task = store.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not task.get("report"):
        raise HTTPException(status_code=409, detail="任务尚未生成报告")
    return pipeline.to_markdown(task)


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str) -> dict[str, str]:
    if store.get_task(task_id) is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    (UPLOAD_DIR / f"{task_id}.mp4").unlink(missing_ok=True)
    for suffix in (".mp3", ".wav"):
        (AUDIO_DIR / f"{task_id}{suffix}").unlink(missing_ok=True)
    frame_dir = FRAME_DIR / task_id
    if frame_dir.exists():
        shutil.rmtree(frame_dir, ignore_errors=True)

    store.delete_task(task_id)
    return {"status": "deleted"}


# 开发便利：同域托管网页端；生产环境建议交给 nginx
WEB_DIR = BASE_DIR.parent / "web"
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
