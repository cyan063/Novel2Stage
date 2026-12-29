"""Background art direction and requests for the shared image candidate pipeline."""

from n2s.core.story_brief import story_brief_context
from n2s.studio.image_gen import ImageRequest

DEFAULT_BACKGROUND_STYLE = "清晰的细暗墨轮廓，低饱和色块，克制的软边过渡，概括表现材质。"
BACKGROUND_LAYOUT = (
    "绘制一张16:9横向二维视觉小说背景。平视对话机位，自然透视，门窗、家具等使用可信的人体尺度。"
    "画面左、中、右的人物头肩区域宜用低对比的大色块。保留开阔的中景和简洁的下沿。"
    "柔和的中性环境光，方便在舞台切换昼夜。只画环境，不画人物、文字、水印或界面。"
)


def background_request(
    location: str,
    name: str,
    description: str,
    style: str,
    *,
    reference: bytes | None,
    reference_kind: str = "",
    story_brief: str = "",
) -> ImageRequest:
    parts = [f"地点：{name}。{description}", style or DEFAULT_BACKGROUND_STYLE, BACKGROUND_LAYOUT]
    if story_brief:
        parts.insert(0, story_brief_context(story_brief))
    if reference:
        subject = {"portrait": "定妆照", "background": "另一张背景"}.get(
            reference_kind, "外部参考图"
        )
        parts.append(
            f"输入图是一张{subject}，仅参考它的线条、色块、笔触和材质处理。"
            "按当前地点重新构图，不沿用参考图的人物、布景、门窗和家具。"
        )
    return ImageRequest(
        prompt="\n".join(parts),
        negative="people, characters, portrait, text, watermark, frame, fisheye, photorealism",
        width=2560,
        height=1440,
        label=f"bg/{location}/candidate",
        portrait=False,
        reference=reference,
    )


def item_popup_request(
    item_id: str,
    label: str,
    description: str,
    style: str = "",
    *,
    reference: bytes | None = None,
    story_brief: str = "",
) -> ImageRequest:
    """构建关键叙事信物特写（``item_popup``）1:1 暗底陈列插画生成请求。"""
    parts = [
        f"叙事关键信物特写：{label}。{description}",
        style or DEFAULT_BACKGROUND_STYLE,
        "绘制一张 1:1 居中陈列的器物/信物特写原画。暗墨柔光底色衬托器物质感与岁月痕迹，"
        "构图干净克制，留出四周呼吸暗角，不画人物手掌、文字标签、水印或 UI 边框。",
    ]
    if story_brief:
        parts.insert(0, story_brief_context(story_brief))
    if reference:
        parts.append("输入图只提供色彩、线条和质感参考，器物形制与构图以当前描述为准。")
    return ImageRequest(
        prompt="\n".join(parts),
        negative="hands, people, portrait, text, watermark, ui frame, photorealism",
        width=1024,
        height=1024,
        label=f"item/{item_id}/candidate",
        portrait=False,
        reference=reference,
    )


def event_cg_request(
    cg_id: str,
    prompt_hint: str,
    style: str = "",
    *,
    character_descriptions: list[str] | None = None,
    reference: bytes | None = None,
    reference_names: list[str] | None = None,
    extra_references: tuple[bytes, ...] = (),
) -> ImageRequest:
    """构建每章高潮破框 16:9 事件 CG 生成请求，自动继承角色定妆人设与作品画风。"""
    parts = [
        prompt_hint,
        style or DEFAULT_BACKGROUND_STYLE,
        "绘制一张 16:9 电影宽银幕视觉小说高潮事件 CG。"
        "采用富有戏剧张力的镜头机位、明暗主光与动作瞬间定格，"
        "人物五官服饰严格保持一致，不画任何对话框、文字标题或水印。",
    ]
    if character_descriptions:
        parts.insert(
            1,
            "仅绘制以下在场角色，服装与外貌以各自当前造型为准："
            + "；".join(character_descriptions),
        )
    elif character_descriptions == []:
        parts.insert(1, "只绘制场景和环境细节，不画人物。")
    if reference_names:
        parts.append(
            "定妆照按输入顺序对应："
            + "、".join(f"第{i}张为{name}" for i, name in enumerate(reference_names, 1))
            + "。逐人保持脸型、发型、服装和配色，勿混用人物特征。"
            "按剧情重新构图，不画分栏或人物设定表。"
        )
    elif reference:
        parts.append(
            "输入图只参考配色、光影、线条与笔触。构图、人物和服装以当前描述为准，不引入参考图中的人物或服装。"
        )
    return ImageRequest(
        prompt="\n".join(parts),
        negative="text, subtitles, speech bubble, watermark, ui, comic panels, deformed hands",
        width=2560,
        height=1440,
        label=f"cg/{cg_id}/candidate",
        portrait=False,
        reference=reference,
        extra_references=extra_references,
    )
