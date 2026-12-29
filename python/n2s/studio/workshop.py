"""作品工坊的面向作者视图（设计文档 6.16.2）：章节清单、待确认收件箱、总览。

本模块只做“把管线产物翻译成作者语言”的纯函数：不调用 LLM、不写管线产物，
对缺失或损坏的中间产物一律降级为空结果，不抛异常，保证界面在任何阶段都可打开。

收件箱条目统一为 ``{id, type, level, text, actions[], ref}``：
- ``type`` 为开放字符串，客户端遇到未知类型按通用条目渲染；
- ``actions`` 为 ``[{id, label}]``，客户端只负责回传所选 ``id``，语义由服务端解释；
- 第三方可通过 ``InboxProvider`` 追加条目，不能改写或删除内置条目。
"""

import re
from collections.abc import Callable
from typing import Any

from n2s.studio.work import WorkConfig

INBOX_TYPE_CHARACTER = "character"
INBOX_TYPE_SCENE = "scene"
INBOX_TYPE_SPEAKER = "speaker"
INBOX_TYPE_VALIDATION = "validation"
INBOX_TYPE_ASSET = "asset"
INBOX_TYPE_LICENSE = "license"

LEVEL_RANK = {"error": 0, "warning": 1, "info": 2}
MAX_INBOX_ITEMS = 200
MAX_PROVIDER_ITEMS = 50

InboxProvider = Callable[[dict[str, Any]], list[dict[str, Any]]]

_CATEGORY_TYPE = {
    "entity_merge": INBOX_TYPE_CHARACTER,
    "scene": INBOX_TYPE_SCENE,
    "annotation": INBOX_TYPE_SPEAKER,
    "pipeline": INBOX_TYPE_VALIDATION,
}

_ACTIONS: dict[str, list[dict[str, str]]] = {
    INBOX_TYPE_CHARACTER: [
        {"id": "merge", "label": "合并"},
        {"id": "keep_separate", "label": "不是同一人"},
    ],
    INBOX_TYPE_SCENE: [{"id": "open", "label": "查看"}, {"id": "dismiss", "label": "已确认"}],
    INBOX_TYPE_SPEAKER: [{"id": "open", "label": "查看"}, {"id": "dismiss", "label": "已确认"}],
    INBOX_TYPE_VALIDATION: [{"id": "open", "label": "查看"}, {"id": "dismiss", "label": "忽略"}],
}
_DEFAULT_ACTIONS = [{"id": "dismiss", "label": "已处理"}]

_PAGE_FOR_TYPE = {
    INBOX_TYPE_CHARACTER: "characters",
    INBOX_TYPE_SCENE: "stage",
    INBOX_TYPE_SPEAKER: "stage",
    INBOX_TYPE_VALIDATION: "stage",
    INBOX_TYPE_ASSET: "assets",
    INBOX_TYPE_LICENSE: "assets",
}


# 管线回退/重试日志：对作者没有可执行动作，归入开发者层而不是收件箱。
# 判定规则：``pipeline`` 类且错误码命中下列前缀或后缀；未登记的 pipeline 条目仍保留在收件箱，
# 以免新增的、确实需要作者处理的校验问题被误吞。
DIAGNOSTIC_CODE_PARTS: tuple[str, ...] = (
    "FALLBACK",
    "SEGMENT_MISSING",
    "WINDOW_FAILED",
    "CHUNK_",
    "RETRY",
    "CACHE",
    "S4_REVIEW_",
)

_CODE_TEXT: dict[str, str] = {
    "S4_LOW_CONFIDENCE": "这句的说话人或语气不太确定",
    "S4_MISSING_SPEAKER": "这句对白没有识别出说话人",
    "S3_SCENE_NEEDS_REVIEW": "这一幕的切分或时间地点不太确定",
    "S2_MERGE_NEEDS_REVIEW": "这两个称呼可能是同一个人",
}


def is_diagnostic(issue: dict[str, Any]) -> bool:
    """管线内部的回退/重试日志，不进作者收件箱。"""
    if str(issue.get("category", "")) != "pipeline":
        return False
    code = str(issue.get("code", "")).upper()
    return any(part in code for part in DIAGNOSTIC_CODE_PARTS)


def split_issues(
    issues: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """拆成（作者可处理, 开发者诊断）两组。"""
    author: list[dict[str, Any]] = []
    diagnostic: list[dict[str, Any]] = []
    for issue in issues:
        (diagnostic if is_diagnostic(issue) else author).append(issue)
    return author, diagnostic


def _author_text(issue: dict[str, Any]) -> str:
    """作者语言的条目文案：已知错误码用人话前缀，并保留原消息中的定位信息。"""
    code = str(issue.get("code", ""))
    message = str(issue.get("message", ""))
    lead = _CODE_TEXT.get(code)
    if lead is None:
        return message
    if "：" in message:
        detail = message.split("：", 1)[1]
    else:
        match = re.search(r"场景\s*(\S+?)（(.+?)）", message)
        detail = f"{match.group(2)}（{match.group(1)}）" if match else ""
    label = f"{lead}：{detail}" if detail else lead
    evidence = str(issue.get("evidence_preview") or "").strip()
    return f"{label}\n原文「{evidence}」" if evidence else label


def inbox_from_review_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 ``ReviewService.get_issues`` 的条目翻译为收件箱条目（已剔除开发者诊断）。"""
    out: list[dict[str, Any]] = []
    for issue in issues:
        if is_diagnostic(issue):
            continue
        category = str(issue.get("category", ""))
        item_type = _CATEGORY_TYPE.get(category, category or INBOX_TYPE_VALIDATION)
        ref = {
            k: issue[k]
            for k in (
                "scene_id",
                "scene_key",
                "segment_id",
                "paragraph_id",
                "candidate_a",
                "candidate_b",
                "candidate_b_id",
                "affected_segments",
                "evidence_paragraphs",
                "preview_chapter_ids",
                "code",
            )
            if issue.get(k) is not None
        }
        out.append(
            {
                "id": str(issue.get("id", "")),
                "type": item_type,
                "level": str(issue.get("level", "warning")),
                "text": _author_text(issue),
                "actions": list(_ACTIONS.get(item_type, _DEFAULT_ACTIONS)),
                "page": _PAGE_FOR_TYPE.get(item_type, "overview"),
                "ref": ref,
            }
        )
    return out


def normalize_provider_item(raw: Any, owner: str) -> dict[str, Any] | None:
    """校验第三方条目：必须有文本；id 强制加 ``<owner>:`` 前缀；动作只保留 id/label。"""
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text", "")).strip()
    raw_id = str(raw.get("id", "")).strip()
    if not text or not raw_id or len(raw_id) > 64 or " " in raw_id:
        return None
    level = str(raw.get("level", "info"))
    if level not in LEVEL_RANK:
        level = "info"
    actions: list[dict[str, str]] = []
    for act in raw.get("actions", []) if isinstance(raw.get("actions"), list) else []:
        if isinstance(act, dict) and str(act.get("id", "")).strip():
            actions.append(
                {"id": str(act["id"]).strip()[:32], "label": str(act.get("label", act["id"]))[:16]}
            )
    return {
        "id": f"{owner}:{raw_id}",
        "type": str(raw.get("type", "extension"))[:32] or "extension",
        "level": level,
        "text": text[:200],
        "actions": actions[:4] or list(_DEFAULT_ACTIONS),
        "page": str(raw.get("page", "overview")),
        "ref": {},
        "owner": owner,
    }


def build_inbox(
    review_issues: list[dict[str, Any]],
    work: WorkConfig,
    *,
    extra_items: list[dict[str, Any]] | None = None,
    providers: dict[str, InboxProvider] | None = None,
    context: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """合并内置与扩展条目，过滤已处理项，返回去重并按严重度稳定排序的全部待办。

    扩展 provider 抛异常只会丢弃该 provider 的条目，不影响内置条目与其他 provider。
    """
    items = inbox_from_review_issues(review_issues)
    items.extend(extra_items or [])
    for owner, provider in (providers or {}).items():
        try:
            produced = provider(dict(context or {}))
        except Exception:
            continue
        if not isinstance(produced, list):
            continue
        for raw in produced[:MAX_PROVIDER_ITEMS]:
            norm = normalize_provider_item(raw, owner)
            if norm is not None:
                items.append(norm)
    dismissed = set(work.inbox_dismissed)
    seen: set[str] = set()
    visible: list[dict[str, Any]] = []
    for it in items:
        iid = it["id"]
        if not iid or iid in dismissed or iid in seen:
            continue
        seen.add(iid)
        visible.append(it)
    visible.sort(key=lambda x: (LEVEL_RANK.get(x["level"], 9), x["id"]))
    return visible


GROUP_MIN_SIZE = 3


def _group_key(item: dict[str, Any]) -> tuple[str, str, str] | None:
    if item["type"] == INBOX_TYPE_CHARACTER or not any(
        action["id"] == "dismiss" for action in item.get("actions", [])
    ):
        return None
    return item["type"], str(item.get("ref", {}).get("code", "")), item["level"]


def group_inbox(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把同类（type + code + level）条目折叠为“组”，减少逐条确认的负担。

    组条目 ``{id, group: true, type, level, text, count, member_ids, actions, page}``：
    - 不足 ``GROUP_MIN_SIZE`` 条的类别保持逐条显示；
    - 角色合并等需要逐个判断的类型不折叠（``merge`` 动作不能批量套用）；
    - 组的动作只保留 ``dismiss``，语义是“这一类我都看过了”，不会替作者做合并等决定；
    - 分组保留全部成员，只有发送给客户端的视图限制展开明细。
    """
    buckets: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for it in items:
        if key := _group_key(it):
            buckets.setdefault(key, []).append(it)
    out: list[dict[str, Any]] = []
    for it in items:
        key = _group_key(it)
        if key is None or len(buckets[key]) < GROUP_MIN_SIZE:
            out.append(it)
            continue
        members = buckets[key]
        if it is not members[0]:
            continue
        lead = _CODE_TEXT.get(key[1]) or it["text"]
        out.append(
            {
                "id": f"group:{key[0]}:{key[1] or 'none'}:{key[2]}",
                "group": True,
                "type": it["type"],
                "level": it["level"],
                "text": f"{lead}（共 {len(members)} 处）",
                "count": len(members),
                "member_ids": [m["id"] for m in members],
                "members": members,
                "actions": [{"id": "dismiss", "label": "这类都已看过"}],
                "page": it.get("page", "overview"),
                "ref": {"code": key[1]},
            }
        )
    return out


def inbox_view(inbox: dict[str, Any]) -> dict[str, Any]:
    """限制顶层行与展开明细的体积，保留全量 count 和 member_ids。"""
    rows = inbox["items"][:MAX_INBOX_ITEMS]
    # 每组至少展示一条，其余明细按待办顺序共享上限。
    extra = MAX_INBOX_ITEMS - sum(1 for row in rows if row.get("group"))
    for index, row in enumerate(rows):
        if row.get("group"):
            members = row["members"][: extra + 1]
            rows[index] = {**row, "members": members}
            extra -= len(members) - 1
    return {**inbox, "items": rows}


def publish_checks(
    *, playable: bool, inbox_count: int, chapter_total: int, chapter_done: int
) -> list[dict[str, Any]]:
    """发布前检查：服务端判定，客户端只展示。素材类检查（占位数、许可证）随素材页补充。"""
    checks: list[dict[str, Any]] = []
    if not playable:
        checks.append(
            {
                "id": "not_built",
                "level": "error",
                "text": "还没有可玩的故事包，请先生成章节",
                "page": "chapters",
            }
        )
        return checks
    checks.append({"id": "built", "level": "ok", "text": "故事包已生成，可以试玩", "page": ""})
    if inbox_count > 0:
        checks.append(
            {
                "id": "inbox",
                "level": "warning",
                "text": f"还有 {inbox_count} 处待确认，建议处理后再发布",
                "page": "overview",
            }
        )
    else:
        checks.append({"id": "inbox_clear", "level": "ok", "text": "没有待确认的问题", "page": ""})
    if chapter_total and chapter_done < chapter_total:
        checks.append(
            {
                "id": "partial",
                "level": "info",
                "text": f"目前只生成了 {chapter_done}/{chapter_total} 章，导出的是已生成部分",
                "page": "chapters",
            }
        )
    return checks


def chapter_rows(
    full_chapters: list[dict[str, Any]],
    work: WorkConfig,
    *,
    generated_chapter_ids: set[str],
    needs_review_chapter_ids: set[str],
    price_per_million_chars: float,
    cached_chars: float = 0.0,
) -> list[dict[str, Any]]:
    """章节清单：状态来自已生成范围、未确认问题与 ``work.json`` 记录，预估按字数折算。"""
    rows: list[dict[str, Any]] = []
    remaining_cache = max(0.0, cached_chars)
    for ch in full_chapters:
        cid = str(ch.get("id", ""))
        rec = work.chapter(cid)
        chars = int(ch.get("char_count", 0))
        if rec.state in ("running", "queued", "failed"):
            state = rec.state
        elif cid in needs_review_chapter_ids:
            state = "warn"
        elif cid in generated_chapter_ids:
            state = "done"
        else:
            state = "none"
        billable = chars
        if state == "none" and remaining_cache > 0:
            used = min(remaining_cache, chars)
            billable = chars - used
            remaining_cache -= used
        estimate = billable * price_per_million_chars / 1_000_000.0 if state == "none" else 0.0
        rows.append(
            {
                "index": int(ch.get("index", len(rows))),
                "id": cid,
                "title": str(ch.get("title", "")),
                "char_count": chars,
                "quote_count": int(ch.get("quote_count", 0)),
                "selected": bool(ch.get("selected", False)),
                "state": state,
                "cost": rec.cost,
                "cost_incomplete": rec.cost_incomplete,
                "estimate": round(estimate, 4),
                "last_error": rec.last_error,
            }
        )
    return rows


def overview_next_step(
    phase: str, inbox_count: int, chapter_total: int, chapter_done: int
) -> dict[str, Any]:
    """总览页“下一步”卡片：文案与目标页由服务端决定，客户端不判断阶段。"""
    if phase in ("", "initialized"):
        return {
            "title": "导入小说原文",
            "detail": "支持文件或粘贴文本",
            "page": "overview",
            "cta": "导入",
        }
    if phase == "imported":
        return {
            "title": "选择章节并生成",
            "detail": "默认选中第 1 章。生成时会自动识别人物与地点，完成后即可试玩。",
            "page": "chapters",
            "cta": "去选章",
        }
    if inbox_count > 0:
        return {
            "title": f"有 {inbox_count} 处需要你确认",
            "detail": "只列出模型不确定的地方，处理完即可继续生成",
            "page": "overview",
            "cta": "去处理",
        }
    if chapter_total and chapter_done < chapter_total:
        return {
            "title": f"已生成 {chapter_done}/{chapter_total} 章",
            "detail": "可以继续选择更多章节生成，或先试玩已生成部分",
            "page": "chapters",
            "cta": "去选章",
        }
    return {
        "title": "全部章节已生成",
        "detail": "检查演出后即可导出",
        "page": "publish",
        "cta": "去发布",
    }
