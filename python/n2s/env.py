"""读取项目根目录的 `.env`（KEY=VALUE 形式）。

只做最小实现，不引入 python-dotenv：支持注释、`export ` 前缀、单双引号和行尾注释。
**不覆盖**已经存在的环境变量，这样 CI 或 shell 里显式设置的值优先。
"""

import os
from pathlib import Path

DEFAULT_ENV_FILE = ".env"


def parse_env(text: str) -> dict[str, str]:
    """解析 .env 文本，忽略空行、注释和格式不对的行。"""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            for marker in ("  #", "\t#"):
                if marker in value:
                    value = value.split(marker, 1)[0].rstrip()
        values[key] = value
    return values


def load_env(path: Path | None = None) -> dict[str, str]:
    """读取并注入环境变量，返回解析到的键值（便于测试，不回显到日志）。"""
    target = path or Path(DEFAULT_ENV_FILE)
    if not target.exists():
        return {}
    values = parse_env(target.read_text(encoding="utf-8"))
    for key, value in values.items():
        if value and key not in os.environ:
            os.environ[key] = value
    return values
