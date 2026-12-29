"""作品进度的面向作者描述（设计文档 6.16.2）。

把管线阶段（``phase``）翻译为大厅与工坊使用的“进度比例、下一步、待确认数”。
客户端只展示这里返回的字段，不自行推断阶段含义；新增阶段或第三方扩展只需在此处登记，
客户端遇到未知取值时按字面显示，不会失败。
"""

from typing import Any

PHASE_FLOW: tuple[str, ...] = ("initialized", "imported", "characters_ready", "story_ready")

_PHASE_TABLE: dict[str, dict[str, Any]] = {
    "initialized": {
        "progress": 0.0,
        "status_text": "等待导入",
        "status_tone": "neutral",
        "next_action": "import",
        "next_action_text": "导入小说原文",
        "resume_page": "overview",
    },
    "imported": {
        "progress": 0.2,
        "status_text": "已切分",
        "status_tone": "neutral",
        "next_action": "extract_characters",
        "next_action_text": "开始生成",
        "resume_page": "chapters",
    },
    "characters_ready": {
        "progress": 0.5,
        "status_text": "人物就绪",
        "status_tone": "info",
        "next_action": "build_story",
        "next_action_text": "确认角色",
        "resume_page": "characters",
    },
    "story_ready": {
        "progress": 1.0,
        "status_text": "可试玩",
        "status_tone": "success",
        "next_action": "play",
        "next_action_text": "进入工坊",
        "resume_page": "stage",
    },
}


def describe_phase(phase: str, chapter_count: int = 0) -> dict[str, Any]:
    """返回某阶段对应的作者可读描述；未知阶段回退为“已切分”之外的中性描述。"""
    row = _PHASE_TABLE.get(phase)
    if row is None:
        return {
            "progress": 0.0,
            "status_text": phase or "未知",
            "status_tone": "neutral",
            "next_action": "",
            "next_action_text": "",
            "resume_page": "overview",
            "pending_count": 0,
        }
    out = dict(row)
    out["pending_count"] = 0
    out["chapter_count"] = max(0, int(chapter_count))
    return out


def _friendly_error(raw: str) -> str:
    """把任务异常转成作者可读的提示；未识别的错误保留原文前 160 字。"""
    text = str(raw)
    table = (
        ("BudgetExceeded", "已超过预算上限，任务已暂停"),
        ("PrivacyBlocked", "尚未允许发送到远程服务，请先在连接中心授权"),
        ("Timeout", "模型响应超时，可点击“从失败处继续”重试"),
        ("LLMTransportError", "模型连接失败，请检查连接中心的端点与网络"),
        ("LLMOutputInvalid", "模型返回的格式不符合要求，可重试"),
    )
    for key, human in table:
        if key in text:
            return human
    return text[:160]
