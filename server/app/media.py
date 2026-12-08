"""媒体处理：用 ffmpeg 抽音频、抽关键帧、读取时长。

依赖系统已安装 ffmpeg / ffprobe，不通过 pip 安装。
"""

import json
import subprocess
from pathlib import Path

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"


def video_duration(video: Path) -> float:
    """返回视频时长（秒），失败返回 0。"""
    try:
        out = subprocess.run(
            [
                FFPROBE, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "json", str(video),
            ],
            capture_output=True, text=True, timeout=30, check=True,
        )
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return 0.0


def extract_audio(video: Path, out_wav: Path, sample_rate: int = 16000) -> Path:
    """从视频中抽单声道 16kHz PCM 音频，供本地 whisper 使用。"""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(video),
            "-vn", "-ac", "1", "-ar", str(sample_rate),
            "-c:a", "pcm_s16le", str(out_wav),
        ],
        capture_output=True, text=True, timeout=600, check=True,
    )
    return out_wav


def extract_audio_mp3(video: Path, out_mp3: Path, bitrate_kbps: int = 32) -> Path:
    """抽单声道 MP3，供腾讯云 ASR 的 Data 参数使用。

    32kbps 下 10 分钟约 2.4MB，base64 后约 3.2MB，可落在 5MB 限制内。
    """
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(video),
            "-vn", "-ac", "1", "-ar", "16000",
            "-b:a", f"{bitrate_kbps}k", str(out_mp3),
        ],
        capture_output=True, text=True, timeout=600, check=True,
    )
    return out_mp3


def extract_frame(video: Path, timestamp_sec: float, out_jpg: Path) -> bool:
    """按时间点抽一帧 JPEG，返回是否成功。"""
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            [
                FFMPEG, "-y", "-ss", f"{timestamp_sec:.3f}", "-i", str(video),
                "-frames:v", "1", "-q:v", "3", str(out_jpg),
            ],
            capture_output=True, text=True, timeout=60, check=True,
        )
        return out_jpg.exists() and out_jpg.stat().st_size > 0
    except Exception:
        return False
