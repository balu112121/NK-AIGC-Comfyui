# -*- coding: utf-8 -*-
"""
南光AIGC-提示词资源库（子节点）

节点类别：南光AIGC/提示词
节点名称：南光AIGC-提示词资源库
"""

import os
import re
import io
import json
import time
import uuid
import base64
import asyncio
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from aiohttp import web
from server import PromptServer


# ══════════════════════════════════════════════════════════════
# 路径
# ══════════════════════════════════════════════════════════════
_BASE_DIR = Path(__file__).resolve().parent.parent
_LIBRARY_DIR = _BASE_DIR / "resources" / "prompt_library"
_IMAGES_DIR = _LIBRARY_DIR / "images"
_INDEX_FILE = _LIBRARY_DIR / "index.json"
_ARK_CONFIG_FILE = _LIBRARY_DIR / "ark_config.json"

_LOCK = threading.Lock()


def _to_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float, bool)):
        return str(v)
    if isinstance(v, list):
        return ",".join(_to_str(x) for x in v)
    if isinstance(v, dict):
        if "value" in v:
            return _to_str(v.get("value"))
        return ""
    return str(v)


def _ensure_dirs():
    _LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    _IMAGES_DIR.mkdir(parents=True, exist_ok=True)


def _load_index() -> list:
    if not _INDEX_FILE.exists():
        return []
    try:
        with _INDEX_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[NK-AIGC] 提示词资源库索引读取失败: {e}")
        return []


def _save_index(items: list):
    _ensure_dirs()
    with _INDEX_FILE.open("w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


# ══════════════════════════════════════════════════════════════
# 宣传图查找
# ══════════════════════════════════════════════════════════════
_PROMO_CANDIDATES = [
    _BASE_DIR / "resources" / "nanko_promo.png",
    _BASE_DIR / "resources" / "nanko_promo.jpg",
    _BASE_DIR / "resources" / "nanko_promo.jpeg",
    _LIBRARY_DIR / "nanko_promo.png",
    _LIBRARY_DIR / "nanko_promo.jpg",
    _LIBRARY_DIR / "nanko_promo.jpeg",
    _BASE_DIR / "images" / "nanko_promo.png",
    _BASE_DIR / "images" / "nanko_promo.jpg",
    _BASE_DIR / "image" / "nanko_promo.png",
    _BASE_DIR / "image" / "nanko_promo.jpg",
    _BASE_DIR / "web" / "js" / "nanko_promo.png",
    _BASE_DIR / "web" / "js" / "nanko_promo.jpg",
]


def _find_promo_file() -> Path | None:
    for p in _PROMO_CANDIDATES:
        if p.exists() and p.is_file():
            return p
    return None


# ══════════════════════════════════════════════════════════════
# 自动分类 / 自动命名
# ══════════════════════════════════════════════════════════════
_CATEGORY_KEYWORDS = [
    ("人物肖像", ["portrait", "人像", "肖像", "少女", "女人", "男人", "女孩", "男孩", "girl", "woman", "man", "face", "脸部", "人物", "角色", "写真", "证件照"]),
    ("风景自然", ["landscape", "风景", "山脉", "海", "森林", "sunset", "sunrise", "mountain", "forest", "scenery", "自然", "海边", "天空", "晚霞", "草原"]),
    ("动漫二次元", ["anime", "动漫", "二次元", "manga", "卡通", "cartoon", "chibi", "插画风", "日漫"]),
    ("产品电商", ["product", "产品", "包装", "package", "bottle", "瓶", "commercial", "电商", "广告", "海报", "主图", "详情页"]),
    ("插画手绘", ["illustration", "插画", "手绘", "drawing", "watercolor", "水彩", "sketch", "素描", "油画", "水墨插画"]),
    ("3D渲染", ["3d", "c4d", "blender", "octane", "渲染", "render", "三维", "黏土", "盲盒"]),
    ("摄影写实", ["photo", "摄影", "photograph", "camera", "镜头", "bokeh", "写实", "realistic", "胶片", "纪实", "棚拍"]),
    ("建筑室内", ["architecture", "建筑", "interior", "室内", "house", "building", "room", "客厅", "卧室", "中式建筑"]),
    ("动物", ["animal", "动物", "cat", "猫", "dog", "狗", "bird", "鸟", "pet", "萌宠", "熊猫"]),
    ("美食", ["food", "美食", "dish", "菜", "cake", "蛋糕", "cuisine", "甜品", "咖啡", "饮品"]),
    ("科幻未来", ["sci-fi", "科幻", "cyber", "赛博", "futuristic", "未来", "space", "太空", "机甲", "飞船"]),
    ("国风古风", ["chinese", "国风", "古风", "汉服", "水墨", "ink", "oriental", "水墨画", "仙侠", "古装", "唐装"]),
]

_UNCLASSIFIED = "未分类"


def _guess_category(positive: str) -> str:
    text = _to_str(positive).lower()
    for cat, kws in _CATEGORY_KEYWORDS:
        for kw in kws:
            if kw.lower() in text:
                return cat
    return _UNCLASSIFIED


def _auto_name(positive: str, negative: str) -> str:
    src = _to_str(positive).strip() or _to_str(negative).strip()
    if not src:
        return f"未命名-{time.strftime('%Y%m%d-%H%M%S')}"
    first_line = src.splitlines()[0].strip()
    name = re.sub(r"[\r\n\t]+", " ", first_line).strip()
    if len(name) > 24:
        name = name[:24].rstrip() + "…"
    return name or f"未命名-{time.strftime('%Y%m%d-%H%M%S')}"


# ══════════════════════════════════════════════════════════════
# 图像保存 / Base64
# ══════════════════════════════════════════════════════════════
def _tensor_to_data_url(image_tensor) -> str:
    try:
        if isinstance(image_tensor, torch.Tensor):
            arr = image_tensor.detach().cpu().numpy()
        else:
            arr = np.asarray(image_tensor)
    except Exception as e:
        print(f"[NK-AIGC] 图像张量转换失败: {e}")
        return ""

    if arr.ndim == 4:
        arr = arr[0]
    if arr.ndim != 3:
        return ""

    if arr.shape[2] not in (1, 3, 4):
        if arr.shape[0] in (1, 3, 4):
            arr = np.transpose(arr, (1, 2, 0))
        else:
            return ""

    if arr.shape[2] == 1:
        arr = np.repeat(arr, 3, axis=2)

    arr = np.clip(arr.astype(np.float32), 0.0, 1.0) * 255.0
    arr = arr.astype(np.uint8)

    mode = "RGBA" if arr.shape[2] == 4 else "RGB"
    img = Image.fromarray(arr, mode=mode)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _save_image(image_tensor) -> str:
    if image_tensor is None:
        return ""

    data_url = _tensor_to_data_url(image_tensor)
    if not data_url:
        return ""

    try:
        b64_part = data_url.split(",", 1)[1]
        raw = base64.b64decode(b64_part)
        _ensure_dirs()
        filename = f"{uuid.uuid4().hex}.png"
        (_IMAGES_DIR / filename).write_bytes(raw)
        return f"images/{filename}"
    except Exception as e:
        print(f"[NK-AIGC] 保存图像失败: {e}")
        return ""


def _add_entry(positive: str, negative: str, image_tensor=None,
               name: str = "", category: str = "", tags: str = "") -> dict:
    _ensure_dirs()
    positive_s = _to_str(positive)
    negative_s = _to_str(negative)
    name_s = _to_str(name).strip()
    category_s = _to_str(category).strip()
    tags_s = _to_str(tags).strip()

    with _LOCK:
        items = _load_index()
        now = time.strftime("%Y-%m-%d %H:%M:%S")

        final_name = name_s or _auto_name(positive_s, negative_s)
        final_cat = category_s
        if not final_cat or final_cat == "自动":
            final_cat = _guess_category(positive_s)

        tag_list = [t.strip() for t in tags_s.split(",") if t.strip()]

        image_rel = ""
        if image_tensor is not None:
            image_rel = _save_image(image_tensor)

        entry = {
            "id": uuid.uuid4().hex[:12],
            "name": final_name,
            "category": final_cat,
            "tags": tag_list,
            "positive": positive_s,
            "negative": negative_s,
            "image": image_rel,
            "created_at": now,
            "updated_at": now,
        }
        items.append(entry)
        _save_index(items)
        return entry


# ══════════════════════════════════════════════════════════════
# 火山方舟配置
# ══════════════════════════════════════════════════════════════
_ARK_CHAT_URL = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"
_ARK_DEFAULT_MODEL = "deepseek-v4-1-flash-economy-261017"
_ARK_MODEL_PRESETS = [
    "deepseek-v4-1-flash-economy-261017",
]
_MAX_TOTAL_CHARS = 1000


def _load_ark_config() -> dict:
    cfg = {
        "api_key": os.environ.get("ARK_API_KEY", ""),
        "model": os.environ.get("ARK_MODEL", _ARK_DEFAULT_MODEL) or _ARK_DEFAULT_MODEL,
    }
    if _ARK_CONFIG_FILE.exists():
        try:
            with _ARK_CONFIG_FILE.open("r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                if saved.get("api_key"):
                    cfg["api_key"] = _to_str(saved["api_key"]).strip()
                if saved.get("model"):
                    cfg["model"] = _to_str(saved["model"]).strip()
        except Exception as e:
            print(f"[NK-AIGC] 方舟配置读取失败: {e}")
    if "doubao" in _to_str(cfg.get("model", "")).lower():
        cfg["model"] = _ARK_DEFAULT_MODEL
    return cfg


def _save_ark_config(api_key: str = "", model: str = ""):
    _ensure_dirs()
    cfg = _load_ark_config()
    api_key_s = _to_str(api_key).strip()
    model_s = _to_str(model).strip()
    if api_key_s:
        cfg["api_key"] = api_key_s
    if model_s:
        if "doubao" in model_s.lower():
            model_s = _ARK_DEFAULT_MODEL
        cfg["model"] = model_s
    try:
        with _ARK_CONFIG_FILE.open("w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[NK-AIGC] 方舟配置保存失败: {e}")


_ARK_RUNTIME_CONFIG = _load_ark_config()

_REVERSE_SYSTEM_PROMPT = """你是一位专业的 AI 绘画提示词工程师。
请根据用户提供的图像，反推出一套可直接用于文生图（如 Stable Diffusion / ComfyUI / 即梦 / 可灵 / 豆包等）的提示词。

严格要求：
1. 正向提示词和负向提示词必须【全部使用中文】生成，不要输出英文提示词（专业缩写如 4K、8K、HDR、RGB 等可保留）。
2. 正向提示词用中文自然语言或中文逗号分隔，覆盖主体、外貌、服装、动作、场景、光线、构图、风格、画质等维度。
3. 负向提示词用中文，列出该图最可能出现的缺陷（如：低画质、模糊、畸形、多余手指、水印、文字、过曝、噪点等）。
4. 字数硬性限制：正向提示词与负向提示词合计不超过 1000 个汉字/字符（正向建议 600~750 字，负向建议 100~250 字）。
5. 只输出一个 JSON 对象，不要输出任何解释、Markdown 代码块或额外文字，格式严格如下：
{"positive":"...","negative":"..."}
"""


def _extract_json_object(text: str) -> dict:
    raw = _to_str(text).strip()
    if not raw:
        return {}
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)

    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass

    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            obj = json.loads(raw[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def _enforce_total_char_limit(positive: str, negative: str,
                              max_total: int = _MAX_TOTAL_CHARS) -> tuple[str, str]:
    positive = _to_str(positive).strip()
    negative = _to_str(negative).strip()

    if len(positive) + len(negative) <= max_total:
        return positive, negative

    neg_limit = min(len(negative), 300)
    pos_limit = max(0, max_total - neg_limit)

    if len(positive) > pos_limit:
        positive = positive[:pos_limit].rstrip("，,、。；; ")

    remain = max_total - len(positive)
    if len(negative) > remain:
        negative = negative[:max(0, remain)].rstrip("，,、。；; ")

    return positive, negative


def _extract_message_content(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(_to_str(item.get("text") or item.get("content") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return _to_str(content)


def _post_ark(body: dict, api_key: str) -> dict:
    req = urllib.request.Request(
        _ARK_CHAT_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body_text = e.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(body_text).get("error", {}).get("message") or body_text
        except Exception:
            msg = body_text
        raise RuntimeError(f"方舟 API HTTP {e.code}: {msg}") from e
    except Exception as e:
        raise RuntimeError(f"方舟 API 请求失败: {e}") from e


def _ark_reverse_prompt(image_tensor, api_key: str,
                        model: str = _ARK_DEFAULT_MODEL,
                        extra_instruction: str = "") -> dict:
    api_key_s = _to_str(api_key).strip()
    if not api_key_s:
        raise RuntimeError("未填写火山方舟 API Key。")

    data_url = _tensor_to_data_url(image_tensor)
    if not data_url:
        raise RuntimeError("没有可用的图像输入，请把图像接入节点的「图像」端口。")

    extra_instruction_s = _to_str(extra_instruction).strip()
    user_text = "请用中文反推这张图像的 AI 绘画提示词（正向和负向都用中文，合计不超过1000字），严格按系统要求输出 JSON。"
    if extra_instruction_s:
        user_text += f"\n附加要求：{extra_instruction_s}"

    target_model = _to_str(model).strip() or _ARK_DEFAULT_MODEL
    if "doubao" in target_model.lower():
        target_model = _ARK_DEFAULT_MODEL

    body = {
        "model": target_model,
        "messages": [
            {"role": "system", "content": _REVERSE_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url, "detail": "high"}},
                    {"type": "text", "text": user_text},
                ],
            },
        ],
        "max_tokens": 2048,
        "temperature": 0.3,
    }

    try:
        data = _post_ark({**body, "thinking": {"type": "disabled"}}, api_key_s)
    except RuntimeError as err:
        if "thinking" in str(err).lower() or "400" in str(err):
            data = _post_ark(body, api_key_s)
        else:
            raise

    content = _extract_message_content(data)
    parsed = _extract_json_object(content)
    positive = _to_str(parsed.get("positive")).strip()
    negative = _to_str(parsed.get("negative")).strip()

    if not positive and not negative:
        positive = _to_str(content).strip()

    if not positive:
        raise RuntimeError(f"模型返回内容无法解析为提示词：{_to_str(content)[:300]}")

    positive, negative = _enforce_total_char_limit(positive, negative, _MAX_TOTAL_CHARS)
    return {"positive": positive, "negative": negative}


# ══════════════════════════════════════════════════════════════
# 路由
# ══════════════════════════════════════════════════════════════
routes = PromptServer.instance.routes


async def _pl_list(_request):
    with _LOCK:
        items = _load_index()
    return web.json_response({"items": items})


async def _pl_delete(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    eid = _to_str(payload.get("id")).strip()
    if not eid:
        return web.json_response({"ok": False, "error": "缺少 id"}, status=400)

    with _LOCK:
        items = _load_index()
        target = next((it for it in items if _to_str(it.get("id")) == eid), None)
        if not target:
            return web.json_response({"ok": False, "error": "条目不存在"}, status=404)

        img_rel = _to_str(target.get("image"))
        if img_rel:
            try:
                (_LIBRARY_DIR / img_rel).unlink()
            except Exception:
                pass

        items = [it for it in items if _to_str(it.get("id")) != eid]
        _save_index(items)

    return web.json_response({"ok": True})


async def _pl_update(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    eid = _to_str(payload.get("id")).strip()
    if not eid:
        return web.json_response({"ok": False, "error": "缺少 id"}, status=400)

    with _LOCK:
        items = _load_index()
        target = next((it for it in items if _to_str(it.get("id")) == eid), None)
        if not target:
            return web.json_response({"ok": False, "error": "条目不存在"}, status=404)

        if "name" in payload:
            target["name"] = _to_str(payload.get("name")).strip() or target.get("name", "未命名")
        if "category" in payload:
            target["category"] = _to_str(payload.get("category")).strip() or _UNCLASSIFIED
        if "positive" in payload:
            target["positive"] = _to_str(payload.get("positive"))
        if "negative" in payload:
            target["negative"] = _to_str(payload.get("negative"))
        if "tags" in payload:
            raw = payload.get("tags")
            if isinstance(raw, list):
                target["tags"] = [t.strip() for t in (_to_str(x) for x in raw) if t.strip()]
            else:
                raw_s = _to_str(raw)
                target["tags"] = [t.strip() for t in raw_s.split(",") if t.strip()]

        new_image_data_url = _to_str(payload.get("image_data_url")).strip()
        remove_image = bool(payload.get("remove_image"))
        if new_image_data_url:
            try:
                b64_part = new_image_data_url.split(",", 1)[1] if "," in new_image_data_url else new_image_data_url
                raw_bytes = base64.b64decode(b64_part)
                _ensure_dirs()
                old_rel = _to_str(target.get("image")).strip()
                if old_rel:
                    try:
                        (_LIBRARY_DIR / old_rel).unlink()
                    except Exception:
                        pass
                filename = f"{uuid.uuid4().hex}.png"
                (_IMAGES_DIR / filename).write_bytes(raw_bytes)
                target["image"] = f"images/{filename}"
            except Exception as e:
                return web.json_response({"ok": False, "error": f"新图像解析失败：{e}"}, status=400)
        elif remove_image:
            old_rel = _to_str(target.get("image")).strip()
            if old_rel:
                try:
                    (_LIBRARY_DIR / old_rel).unlink()
                except Exception:
                    pass
            target["image"] = ""

        target["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save_index(items)
        return web.json_response({"ok": True, "item": target})


async def _pl_image(request):
    rel = _to_str(request.query.get("path")).strip()
    if not rel:
        return web.json_response({"error": "缺少 path"}, status=400)

    try:
        base = _LIBRARY_DIR.resolve()
        full = (base / rel).resolve()
        if not str(full).startswith(str(base) + os.sep):
            return web.json_response({"error": "非法路径"}, status=403)
        if not full.exists():
            return web.json_response({"error": "文件不存在"}, status=404)
        resp = web.FileResponse(full)
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return resp
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def _pl_save_now(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    positive = _to_str(payload.get("positive")).strip()
    negative = _to_str(payload.get("negative")).strip()
    name = _to_str(payload.get("name")).strip()
    category = _to_str(payload.get("category")).strip() or "自动"
    tags = _to_str(payload.get("tags")).strip()
    image_data_url = _to_str(payload.get("image_data_url")).strip()

    image_tensor = None
    if image_data_url:
        try:
            b64_part = image_data_url.split(",", 1)[1] if "," in image_data_url else image_data_url
            raw = base64.b64decode(b64_part)
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            arr = np.asarray(img).astype(np.float32) / 255.0
            image_tensor = torch.from_numpy(arr)[None, ...]
        except Exception as e:
            return web.json_response({"ok": False, "error": f"图像解析失败：{e}"}, status=400)

    try:
        entry = _add_entry(
            positive=positive,
            negative=negative,
            image_tensor=image_tensor,
            name=name,
            category=category,
            tags=tags,
        )
        return web.json_response({"ok": True, "entry": entry})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def _pl_promo(_request):
    file_path = _find_promo_file()
    if not file_path:
        return web.json_response({"error": "未找到宣传图"}, status=404)
    resp = web.FileResponse(file_path)
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


async def _pl_promo_upload(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    data_url = _to_str(payload.get("image_data_url")).strip()
    if not data_url:
        return web.json_response({"ok": False, "error": "缺少图像数据"}, status=400)

    try:
        b64_part = data_url.split(",", 1)[1] if "," in data_url else data_url
        raw = base64.b64decode(b64_part)
        _ensure_dirs()
        target = _LIBRARY_DIR / "nanko_promo.png"
        target.write_bytes(raw)
        return web.json_response({"ok": True, "path": str(target)})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def _pl_set_config(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    api_key = _to_str(payload.get("api_key")).strip()
    model = _to_str(payload.get("model")).strip() or _ARK_DEFAULT_MODEL
    if "doubao" in model.lower():
        model = _ARK_DEFAULT_MODEL

    if api_key:
        _ARK_RUNTIME_CONFIG["api_key"] = api_key
    if model:
        _ARK_RUNTIME_CONFIG["model"] = model

    _save_ark_config(api_key=api_key, model=model)

    return web.json_response({
        "ok": True,
        "configured": bool(_ARK_RUNTIME_CONFIG.get("api_key")),
        "model": _ARK_RUNTIME_CONFIG.get("model", _ARK_DEFAULT_MODEL),
    })


async def _pl_get_config(_request):
    return web.json_response({
        "configured": bool(_ARK_RUNTIME_CONFIG.get("api_key")),
        "model": _ARK_RUNTIME_CONFIG.get("model", _ARK_DEFAULT_MODEL),
        "has_api_key": bool(_ARK_RUNTIME_CONFIG.get("api_key")),
    })


async def _pl_reverse(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    data_url = _to_str(payload.get("image_data_url")).strip()
    api_key = _to_str(payload.get("api_key")).strip()
    model = _to_str(payload.get("model")).strip() or _ARK_DEFAULT_MODEL
    extra = _to_str(payload.get("extra_instruction")).strip()

    if "doubao" in model.lower():
        model = _ARK_DEFAULT_MODEL

    if not api_key:
        api_key = _to_str(_ARK_RUNTIME_CONFIG.get("api_key")).strip()
    else:
        _ARK_RUNTIME_CONFIG["api_key"] = api_key

    if model:
        _ARK_RUNTIME_CONFIG["model"] = model
    else:
        model = _to_str(_ARK_RUNTIME_CONFIG.get("model")).strip() or _ARK_DEFAULT_MODEL

    if not data_url:
        return web.json_response({"ok": False, "error": "缺少图像数据，请确认节点「图像」端口已接入"}, status=400)
    if not api_key:
        return web.json_response({"ok": False, "error": "请先填写火山方舟 API Key"}, status=400)

    try:
        b64_part = data_url.split(",", 1)[1] if "," in data_url else data_url
        raw = base64.b64decode(b64_part)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        arr = np.asarray(img).astype(np.float32) / 255.0
        tensor = torch.from_numpy(arr)[None, ...]
    except Exception as e:
        return web.json_response({"ok": False, "error": f"图像解析失败：{e}"}, status=400)

    try:
        result = await asyncio.to_thread(_ark_reverse_prompt, tensor, api_key, model, extra)
        return web.json_response({"ok": True, "model": model, **result})
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=200)


async def _pl_ark_models(_request):
    return web.json_response({"models": _ARK_MODEL_PRESETS})


for _prefix in ("/nk_aigc/prompt_library", "/api/nk_aigc/prompt_library"):
    routes.get(f"{_prefix}/list")(_pl_list)
    routes.post(f"{_prefix}/delete")(_pl_delete)
    routes.post(f"{_prefix}/update")(_pl_update)
    routes.get(f"{_prefix}/image")(_pl_image)
    routes.post(f"{_prefix}/save")(_pl_save_now)
    routes.get(f"{_prefix}/promo")(_pl_promo)
    routes.post(f"{_prefix}/promo/upload")(_pl_promo_upload)
    routes.post(f"{_prefix}/reverse")(_pl_reverse)
    routes.get(f"{_prefix}/ark_models")(_pl_ark_models)
    routes.post(f"{_prefix}/config")(_pl_set_config)
    routes.get(f"{_prefix}/config")(_pl_get_config)


# ══════════════════════════════════════════════════════════════
# 节点类
# ══════════════════════════════════════════════════════════════
class NK_AIGC_PromptLibrary:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "正向提示词": ("STRING", {"multiline": True, "default": ""}),
                "负向提示词": ("STRING", {"multiline": True, "default": ""}),
            },
            "optional": {
                "图像": ("IMAGE", {"forceInput": True}),
                "提示词命名": ("STRING", {"multiline": False, "default": ""}),
                "分类": ("STRING", {"multiline": False, "default": "自动"}),
                "标签": ("STRING", {"multiline": False, "default": ""}),
                "自动入库": ("BOOLEAN", {"default": True}),
                "自动反推": ("BOOLEAN", {"default": False}),
                "反推附加要求": ("STRING", {"multiline": False, "default": ""}),
            },
        }

    RETURN_TYPES = ("STRING", "STRING")
    RETURN_NAMES = ("正向提示词", "负向提示词")
    FUNCTION = "save_to_library"
    CATEGORY = "南光AIGC/提示词"
    OUTPUT_NODE = True

    def save_to_library(self, 正向提示词="", 负向提示词="", 图像=None,
                        提示词命名="", 分类="自动", 标签="", 自动入库=True,
                        自动反推=False, 反推附加要求="", **kwargs):
        # 兼容旧工作流中可能残留的「条目名称」参数
        legacy_name = kwargs.get("条目名称", "")
        entry_name = _to_str(提示词命名).strip() or _to_str(legacy_name).strip()
        positive = _to_str(正向提示词)
        negative = _to_str(负向提示词)
        extra_req = _to_str(反推附加要求)
        entry_cat = _to_str(分类) or "自动"
        entry_tags = _to_str(标签)

        ui = {
            "prompt_library": {
                "saved": False,
                "entry": None,
                "image_base64": "",
                "auto_reversed": False,
            }
        }

        if 图像 is not None:
            try:
                ui["prompt_library"]["image_base64"] = _tensor_to_data_url(图像)
            except Exception as e:
                print(f"[NK-AIGC] 图像转 Base64 失败: {e}")

        if bool(自动反推) and 图像 is not None and not positive.strip():
            api_key = _to_str(_ARK_RUNTIME_CONFIG.get("api_key") or os.environ.get("ARK_API_KEY", "")).strip()
            model = _to_str(_ARK_RUNTIME_CONFIG.get("model") or _ARK_DEFAULT_MODEL).strip() or _ARK_DEFAULT_MODEL
            if api_key:
                try:
                    result = _ark_reverse_prompt(图像, api_key, model, extra_req)
                    positive = _to_str(result.get("positive"))
                    negative = _to_str(result.get("negative"))
                    ui["prompt_library"]["auto_reversed"] = True
                    print(f"[NK-AIGC] 后端自动反推完成（{model}）")
                except Exception as e:
                    print(f"[NK-AIGC] 后端自动反推失败: {e}")
                    ui["prompt_library"]["auto_reverse_error"] = str(e)
            else:
                msg = "已开启「自动反推」，但未配置 API Key。请点击节点上的「🔑 设置方舟 API Key」保存一次。"
                print(f"[NK-AIGC] {msg}")
                ui["prompt_library"]["auto_reverse_error"] = msg

        if bool(自动入库):
            try:
                entry = _add_entry(
                    positive=positive,
                    negative=negative,
                    image_tensor=图像,
                    name=entry_name,
                    category=entry_cat,
                    tags=entry_tags,
                )
                ui["prompt_library"]["saved"] = True
                ui["prompt_library"]["entry"] = entry
                print(f"[NK-AIGC] 已入库：「{entry['name']}」 分类：{entry['category']}")
            except Exception as e:
                print(f"[NK-AIGC] 入库失败: {e}")
                ui["prompt_library"]["saved"] = False
                ui["prompt_library"]["error"] = str(e)

        return {"ui": ui, "result": (positive, negative)}


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_PromptLibrary": NK_AIGC_PromptLibrary,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_PromptLibrary": "南光AIGC-提示词资源库",
}