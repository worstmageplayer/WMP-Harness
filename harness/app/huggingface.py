import re
from typing import Any
from urllib.parse import quote

import httpx

from .config import get_env

BASE_URL = "https://huggingface.co"


class HubError(ValueError):
    pass


def headers() -> dict[str, str]:
    token = get_env("HF_TOKEN", "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


async def _get_json(client: httpx.AsyncClient, path: str, params: dict[str, str] | None = None) -> Any:
    try:
        resp = await client.get(f"{BASE_URL}{path}", params=params, headers={"Accept": "application/json", **headers()})
    except httpx.HTTPError as exc:
        raise HubError(f"Couldn't reach Hugging Face ({type(exc).__name__})") from exc
    if resp.status_code == 404:
        raise HubError("Repo not found on Hugging Face")
    if resp.status_code in (401, 403):
        raise HubError("Repo is gated or private. Set HF_TOKEN in .env")
    if resp.status_code != 200:
        raise HubError(f"Hugging Face answered HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise HubError("Hugging Face sent an unreadable answer") from exc


async def repo_details(client: httpx.AsyncClient, repo: str) -> dict[str, Any]:
    details = await _get_json(client, f"/api/models/{repo}")
    if not isinstance(details, dict):
        raise HubError("Hugging Face sent an unreadable answer")
    return details


async def gguf_files(client: httpx.AsyncClient, repo: str, rev: str) -> list[dict[str, Any]]:
    tree = await _get_json(client, f"/api/models/{repo}/tree/{quote(rev, safe='')}", {"recursive": "true"})
    files: list[dict[str, Any]] = []
    for item in tree if isinstance(tree, list) else []:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        path = str(item.get("path") or "")
        lfs = item.get("lfs") if isinstance(item.get("lfs"), dict) else {}
        oid = str(lfs.get("oid") or item.get("oid") or "").strip()
        if path.lower().endswith(".gguf") and re.fullmatch(r"[0-9a-f]{40,64}", oid):
            files.append({"path": path, "oid": oid, "size": int(lfs.get("size") or item.get("size") or 0)})
    return files
