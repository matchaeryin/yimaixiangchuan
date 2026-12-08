"""LabLens 服务端配置。

所有可调参数通过环境变量注入，便于服务器部署时不改代码。
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# 支持本地 .env（服务器由 systemd EnvironmentFile 注入，setdefault 不会覆盖）
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _key, _value = _line.split("=", 1)
        os.environ.setdefault(_key.strip(), _value.strip())

DATA_DIR = Path(os.getenv("LABLENS_DATA_DIR", str(BASE_DIR / "data")))
UPLOAD_DIR = DATA_DIR / "uploads"
AUDIO_DIR = DATA_DIR / "audio"
FRAME_DIR = DATA_DIR / "frames"
DB_PATH = DATA_DIR / "lablens.db"

# ASR：hy（腾讯混元 ASR，默认）或 whisper（本地 faster-whisper）
ASR_PROVIDER = os.getenv("LABLENS_ASR_PROVIDER", "hy")

# 腾讯混元 ASR（只接受公网可访问的音频 URL）
HY_ASR_BASE_URL = os.getenv("HY_ASR_BASE_URL", "https://tokenhub.tencentmaas.com")
HY_ASR_API_KEY = os.getenv("HY_ASR_API_KEY", "")
HY_ASR_MODEL = os.getenv("HY_ASR_MODEL", "hy-asr-3.0-preview")

# ASR 服务回源拉取音频的公网前缀，需指向本服务可公开访问的地址
PUBLIC_BASE = os.getenv("LABLENS_PUBLIC_BASE", "http://127.0.0.1:8080")

# 本地 whisper（备用）
WHISPER_MODEL = os.getenv("LABLENS_WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("LABLENS_WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE = os.getenv("LABLENS_WHISPER_COMPUTE", "int8")

# LLM：任何 OpenAI 兼容接口（腾讯 hy3 / DeepSeek 等）
LLM_BASE_URL = os.getenv("LABLENS_LLM_BASE_URL", "")
LLM_API_KEY = os.getenv("LABLENS_LLM_API_KEY", "")
LLM_MODEL = os.getenv("LABLENS_LLM_MODEL", "")
LLM_TIMEOUT = float(os.getenv("LABLENS_LLM_TIMEOUT", "120"))

# 单个分片上限 8MB，超过由客户端自行切分
MAX_CHUNK_BYTES = 8 * 1024 * 1024

for _d in (DATA_DIR, UPLOAD_DIR, AUDIO_DIR, FRAME_DIR):
    _d.mkdir(parents=True, exist_ok=True)
