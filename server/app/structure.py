"""结构化：把带时间戳的转写片段，变成结构化的实验记录 JSON。

设计要点：
- 只允许模型引用转写文本里真实出现的内容，不虚构材料或步骤
- 每条步骤与注意事项都带 start 时间戳，前端据此跳转视频
- 未配置 LLM 时降级为「仅转写」结果，服务不报错
"""

import json
import logging
import re
from typing import Any

from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_TIMEOUT

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是实验记录整理助手，服务于生物/医学实验室。
你会收到一段实验操作的语音转写，每段带开始时间（秒）。
你的任务是把口语内容整理成结构化实验记录。

严格遵循：
1. 只使用转写里真实出现的信息，禁止编造材料、步骤、结论。
2. 口语里的"这个""那个"结合上下文补全，但不确定就保留原意。
3. 操作步骤按时间顺序，每条必须引用原文对应的时间戳。
4. 注意事项只提取"经验性、避坑类"语句，例如"别用国产的会裂""要贴壁加"。
   标准操作流程本身不算注意事项。
5. 异常记录只提取操作人提到的意外现象，例如"有点飘""变黄了"。
6. 可根据上下文纠正明显的同音错字，例如"吸气就培养基"→"吸弃旧培养基"。
   但只允许改通用词汇：专业术语、试剂名、仪器名、数值一律照抄原文，
   拿不准就保留原文，禁止猜测性替换。
7. 如果某类内容没有，返回空数组，不要凑数。

只输出 JSON，不要任何解释文字，格式：
{
  "title": "实验名称，8字以内，从内容推断",
  "materials": ["材料或试剂名"],
  "steps": [
    {"start": 12.3, "action": "操作描述，一句话", "timestamp_text": "00:12"}
  ],
  "cautions": [
    {"start": 71.5, "text": "注意事项", "timestamp_text": "01:11"}
  ],
  "anomalies": [
    {"start": 366.0, "text": "异常现象", "timestamp_text": "06:06"}
  ]
}"""


def _fmt_ts(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _prepare_input(segments: list[dict[str, Any]]) -> str:
    lines = []
    for seg in segments:
        lines.append(f"[{_fmt_ts(seg['start'])}] ({seg['start']}s) {seg['text']}")
    return "\n".join(lines)


def _parse_json(text: str) -> dict[str, Any] | None:
    """兼容模型把 JSON 包在 ```json 代码块里的情况。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # 尝试截取第一个 { 到最后一个 }
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
    return None


def _fallback(segments: list[dict[str, Any]]) -> dict[str, Any]:
    """无 LLM 时的降级结果：只有时间轴文本。"""
    return {
        "title": "未命名实验",
        "materials": [],
        "steps": [
            {
                "start": s["start"],
                "action": s["text"],
                "timestamp_text": _fmt_ts(s["start"]),
            }
            for s in segments
        ],
        "cautions": [],
        "anomalies": [],
        "_degraded": True,
    }


def structure(segments: list[dict[str, Any]]) -> dict[str, Any]:
    if not segments:
        return _fallback([])

    if not (LLM_API_KEY and LLM_BASE_URL and LLM_MODEL):
        logger.warning("未配置 LLM，返回仅转写结果")
        return _fallback(segments)

    try:
        from openai import OpenAI

        client = OpenAI(
            api_key=LLM_API_KEY,
            base_url=LLM_BASE_URL,
            timeout=LLM_TIMEOUT,
        )
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _prepare_input(segments)},
            ],
            temperature=0.2,
            max_tokens=4096,
        )
        content = resp.choices[0].message.content or ""
        parsed = _parse_json(content)
        if parsed is None:
            logger.error("LLM 返回无法解析为 JSON，降级。原文前 200 字：%s", content[:200])
            return _fallback(segments)

        # 补齐前端需要的字段，避免缺字段导致渲染失败
        parsed.setdefault("title", "未命名实验")
        parsed.setdefault("materials", [])
        parsed.setdefault("steps", [])
        parsed.setdefault("cautions", [])
        parsed.setdefault("anomalies", [])
        return parsed
    except Exception as exc:
        logger.exception("LLM 结构化失败，降级为仅转写：%s", exc)
        return _fallback(segments)
