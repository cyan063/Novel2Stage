"""故事包中解析所得素材的相对路径。"""

from n2s.core.io import compact_path_name
from n2s.core.models import AssetRequest


def asset_output_path(asset_id: str, req: AssetRequest, extension: str) -> str:
    if req.kind == "portrait":
        char_folder = req.character or "character"
        expression = req.expression or "neutral"
        variant = f"{req.variant}_" if req.variant and req.variant != "default" else ""
        return f"assets/characters/{char_folder}/{variant}{expression}{extension}"

    stem = compact_path_name(asset_id.replace(".", "_"), 40)
    if req.kind == "background":
        folder = "backgrounds"
    elif req.kind == "item":
        folder = "items"
    elif req.kind == "cg":
        folder = "cg"
    elif req.kind in ("bgm", "ambient", "sfx"):
        folder = "audio"
    else:
        folder = "misc"
    return f"assets/{folder}/{stem}{extension}"
