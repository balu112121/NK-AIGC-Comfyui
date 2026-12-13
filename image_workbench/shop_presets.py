"""南光AIGC 改造预设（Shop Presets）——从磁盘挑一条成品，原样返回。

prompt/look_prompt/*.md 是手写的成品提示词，一条对应一个组合。
"""
from __future__ import annotations

import re
from pathlib import Path

from aiohttp import web
from server import PromptServer

SLOT_ORDER = ("base", "cloth", "pose", "hair")
ACTIVE_ORDER = ("cloth", "pose", "hair")
SLOT_LABELS = {"base": "底图", "cloth": "服装", "pose": "姿势", "hair": "发型"}

PRESET_ROOT = Path(__file__).resolve().parents[1] / "prompt" / "look_prompt"
PRESET_MAX_CHARS = 65536

_INDEX_PREFIX = re.compile(r"^\d+\s*[-_.、]?\s*")
_SLOT_SPLIT = re.compile(r"[,，、\s]+")


def _parse(path: Path) -> dict | None:
    text = path.read_text(encoding="utf-8-sig")
    meta: dict[str, str] = {}
    body = text.strip()
    if body.startswith("---"):
        head, _, tail = body[3:].partition("\n---")
        body = tail.strip()
        for line in head.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip().lower()] = value.strip()

    slots = [s for s in _SLOT_SPLIT.split(str(meta.get("slots") or "")) if s in ACTIVE_ORDER]
    if not slots or not body:
        return None
    if len(body) > PRESET_MAX_CHARS:
        body = body[:PRESET_MAX_CHARS]

    title = (meta.get("title") or _INDEX_PREFIX.sub("", path.stem)).strip()
    return {
        "id": path.stem,
        "title": title,
        "slots": [s for s in ACTIVE_ORDER if s in set(slots)],
        "text": body,
    }


def list_presets() -> list[dict]:
    if not PRESET_ROOT.is_dir():
        return []
    out: list[dict] = []
    for path in sorted(PRESET_ROOT.glob("*.md"), key=lambda p: p.stem):
        try:
            item = _parse(path)
        except OSError:
            continue
        if item:
            out.append(item)
    return out


async def get_presets(_request):
    return web.json_response(
        {
            "presets": list_presets(),
            "slots_order": list(SLOT_ORDER),
            "active_order": list(ACTIVE_ORDER),
            "slots_labels": SLOT_LABELS,
        }
    )


_ROUTES_REGISTERED = False


def register_shop_routes() -> bool:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return True
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return False
    routes = instance.routes
    for prefix in ("/nanko/image-workbench/shop", "/nanko/shop"):
        routes.get(f"{prefix}/presets")(get_presets)
    _ROUTES_REGISTERED = True
    return True


register_shop_routes()
