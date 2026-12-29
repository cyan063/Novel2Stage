"""列出网关可用的模型（只读，不发送原文）。

用法：``python eval/tools/list_models.py [--base-url URL] [--api-key-env NAME]``
默认从项目根目录的 `.env` 读取 BASE_URL 和 API_KEY。
"""

import argparse
from pathlib import Path

import httpx

from n2s.env import load_env


def main() -> None:
    load_env(Path(".env"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key-env", default="API_KEY")
    args = parser.parse_args()

    import os

    base = (args.base_url or os.environ.get("BASE_URL") or "").rstrip("/")
    if not base:
        raise SystemExit("BASE_URL is not set (put it in .env)")
    key = os.environ.get(args.api_key_env)
    if not key:
        raise SystemExit(f"{args.api_key_env} is not set")

    response = httpx.get(
        base + ("" if base.endswith("/v1") else "/v1") + "/models",
        headers={"Authorization": f"Bearer {key}"},
        timeout=30,
    )
    print("status:", response.status_code)
    if response.status_code != 200:
        print(response.text[:500])
        raise SystemExit(1)
    data = response.json()
    items = data.get("data") if isinstance(data, dict) else data
    for item in items or []:
        if isinstance(item, dict):
            print("-", item.get("id"))
        else:
            print("-", item)


if __name__ == "__main__":
    main()
