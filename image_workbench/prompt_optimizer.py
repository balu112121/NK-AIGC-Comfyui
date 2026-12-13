"""南光AIGC 提示词优化 · HTTP 路由"""
from __future__ import annotations

import asyncio
import base64
import io
import re
from pathlib import Path

from aiohttp import web
from PIL import Image
from server import PromptServer

from ..api import api as nanko_api

# 发给大模型的参考图：最长边缩放上限
API_IMAGE_MAX_SIDE = 512
API_IMAGE_JPEG_QUALITY = 60


PROMPT_ROOT = Path(__file__).resolve().parents[1] / "prompt"
API_PROMPT_ROOT = PROMPT_ROOT / "api_prompt"
FIXED_PROMPT_ROOT = PROMPT_ROOT / "fixed_prompt"
LOOK_PROMPT_ROOT = PROMPT_ROOT / "look_prompt"
API_ALIASES = {"t2i", "i2i", "api", "api_prompt"}
FIXED_ALIASES = {"fixed", "fixed_prompt"}
LOOK_ALIASES = {"look", "look_prompt"}
TEMPLATE_DEFAULT_TITLE = "自由发挥 (默认)"
TEMPLATE_MAX_CHARS = 65536
_TEMPLATE_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _template_dir(kind: str) -> Path:
    key = str(kind or "api").strip().lower()
    if key in API_ALIASES:
        return API_PROMPT_ROOT
    if key in FIXED_ALIASES:
        return FIXED_PROMPT_ROOT
    if key in LOOK_ALIASES:
        return LOOK_PROMPT_ROOT
    raise ValueError(f"未知模板类型: {kind}")


def _clean_template_name(name) -> str:
    value = str(name or "").strip()
    if value.lower().endswith(".md"):
        value = value[:-3].strip()
    if (
        not value
        or len(value) > 80
        or value.startswith(".")
        or value.endswith(".")
        or value == TEMPLATE_DEFAULT_TITLE
        or _TEMPLATE_BAD_CHARS.search(value)
    ):
        raise ValueError('模板名称无效：不能为空，且不能包含 \\ / : * ? " < > | 等字符')
    return value


def _list_templates(kind: str) -> list[str]:
    folder = _template_dir(kind)
    if not folder.is_dir():
        return []
    return sorted((p.stem for p in folder.glob("*.md") if p.is_file()), key=str.casefold)


def _read_template(kind: str, name) -> str:
    path = _template_dir(kind) / f"{_clean_template_name(name)}.md"
    if not path.is_file():
        raise FileNotFoundError(f"模板不存在: {name}")
    return path.read_text(encoding="utf-8-sig")


def _write_template(kind: str, name, content) -> str:
    clean = _clean_template_name(name)
    body = str(content or "")
    if len(body) > TEMPLATE_MAX_CHARS:
        raise ValueError(f"模板内容过长（上限 {TEMPLATE_MAX_CHARS} 字符）")
    folder = _template_dir(kind)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{clean}.md").write_text(body, encoding="utf-8")
    return clean


def _template_instruction(template: str) -> tuple[str, str]:
    value = str(template or "").strip()
    if not value:
        return value, ""
    kind, sep, name = value.partition("/")
    if not sep:
        kind, name = "api", value
    try:
        return name, _read_template(kind, name).strip()
    except (OSError, ValueError):
        return name, ""


def _system_prompt(task, labels, output_language="中文", user_prompt="", template=""):
    is_i2i = bool(labels) or str(task).upper() == "I2I"
    labels_str = ", ".join(labels) if labels else "None"
    lang_rule = (
        "Output all final prompt content in Chinese (简体中文)."
        if output_language == "中文" else
        "Output all final prompt content in natural, descriptive English."
    )
    if is_i2i:
        lang_rule += " Keep technical tags like <imageN> and style markers exact."

    template_name, custom_instruction = _template_instruction(template)

    if custom_instruction:
        return (
            f"You are an expert visual prompt engineer for diffusion models (Midjourney, SDXL, Flux).\n"
            f"Active Template Strategy: {template_name}\n"
            f"Available reference labels: {labels_str}\n\n"
            f"Specialized Instructions:\n{custom_instruction}\n\n"
            f"Output Language Requirement: {lang_rule}\n"
            "Return only the final production-ready prompt without markdown blocks or conversational text."
        )

    if is_i2i:
        return (
            "You are an expert visual prompt engineer for diffusion-based image generation (Midjourney, SDXL, Flux).\n"
            f"Current Mode: Image-to-Image / Multi-Reference Conditioning (I2I).\n"
            f"Available reference labels: {labels_str}.\n\n"
            "Rules:\n"
            "1. Analyze the uploaded reference images corresponding to tags like <image1>, <image2>, etc.\n"
            "2. Identify the key subject identities, composition, art style, lighting, color palette, and textures from the references.\n"
            "3. Seamlessly integrate the user's creative prompt with the visual references. Explicitly specify which traits are inherited "
            "from which <imageN> (e.g., facial features/clothing from <image1>, pose/composition from <image2>).\n"
            "4. Output a single, cohesive, production-ready image generation prompt. Describe subject details, environment, lighting, lens/camera framing, and artistic atmosphere in vivid detail.\n"
            "5. Strict constraints: Do NOT invent tags that are not in the available list. Do NOT output markdown fences, greetings, or explanations. Only return the final refined prompt.\n"
            f"6. {lang_rule}"
        )
    else:
        return (
            "You are an expert visual prompt engineer for state-of-the-art image diffusion models (Midjourney, SDXL, Flux).\n"
            "Current Mode: Text-to-Image (T2I).\n\n"
            "Rules:\n"
            "1. Expand the user's brief idea into a rich, photorealistic or stylistically defined visual description.\n"
            "2. Structure the prompt clearly: Subject (appearance, anatomy, clothing, expression) -> Action/Pose -> Environment/Background -> "
            "Lighting (golden hour, volumetric, softbox, rim light) -> Composition & Camera (shot angle, depth of field, lens focal length) -> Atmosphere/Artistic Mood.\n"
            "3. If the user specified a style (e.g., anime, cinematic photography, oil painting), amplify it with authentic industry terminology.\n"
            "4. Output only the final prompt text. Do not wrap in markdown quotes or add chat commentary.\n"
            f"5. {lang_rule}"
        )


def _media_data_url(item: dict) -> str | None:
    item = item if isinstance(item, dict) else {}

    legacy = item.get("images")
    if isinstance(legacy, list) and legacy and isinstance(legacy[0], str) and legacy[0].startswith("data:"):
        return legacy[0]

    name = item.get("name")
    if not isinstance(name, str) or not name:
        return None
    try:
        from ..nodes.load_image_workbench import _apply_crop, _load_image
        image = _load_image(name)
        crop = item.get("crop")
        if isinstance(crop, dict):
            bound = crop.get("image")
            if bound is not None and str(bound) != name:
                crop = None
            image = _apply_crop(image, crop)
        array = (image[0].clamp(0, 1).cpu().numpy() * 255.0).astype("uint8")
        pil = Image.fromarray(array, "RGB")
        scale = min(1.0, API_IMAGE_MAX_SIDE / max(pil.width, pil.height))
        if scale < 1.0:
            pil = pil.resize(
                (max(1, round(pil.width * scale)), max(1, round(pil.height * scale))),
                Image.Resampling.LANCZOS,
            )
        buffer = io.BytesIO()
        pil.save(buffer, format="JPEG", quality=API_IMAGE_JPEG_QUALITY)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:
        return None


def _user_parts(prompt: str, media: list[dict], read_media: bool) -> list[dict]:
    parts = [{"type": "text", "text": "User description:\n" + (prompt or "Create a high-quality visual masterpiece.")}]
    for item in media:
        label = str(item.get("label") or "")
        if read_media:
            data_url = _media_data_url(item)
            if data_url:
                parts.append({"type": "text", "text": f"Reference image for {label}:"})
                parts.append({"type": "image_url", "image_url": {"url": data_url, "detail": "low"}})
        else:
            parts.append({"type": "text", "text": f"Reference image slot: {label}."})
    return parts


def _strip_filenames(text: str) -> str:
    return re.sub(
        r"(?<![\w/\\])[\w .()\-\u4e00-\u9fff]+\.(?:png|jpe?g|webp|bmp|gif)(?!\w)",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()


_ROUTES_REGISTERED = False
_ACTIVE_REQUESTS: dict[str, asyncio.Task] = {}


def _build_messages(payload: dict) -> list[dict]:
    task = str(payload.get("task") or "T2I")
    template = str(payload.get("template") or "")
    media = payload.get("media") if isinstance(payload.get("media"), list) else []
    labels = [str(item.get("label")) for item in media if item.get("label")]
    user_prompt = str(payload.get("prompt") or "")
    system = _system_prompt(task, labels, "中文", user_prompt, template=template)
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": _user_parts(user_prompt, media, True)},
    ]


async def _run_prompt_optimization(payload: dict) -> str:
    ok, message = nanko_api.check_settings()
    if not ok:
        raise ValueError(message)
    result = await asyncio.to_thread(nanko_api.chat, _build_messages(payload), temperature=0.4)
    cleaned = _strip_filenames(result).strip()
    if not cleaned:
        raise RuntimeError("API 返回了空提示词")
    return cleaned


async def list_prompt_templates(_request):
    api_list = _list_templates("api")
    return web.json_response({"api": api_list, "t2i": api_list, "i2i": api_list})


async def list_fixed_prompts(_request):
    return web.json_response({"items": _list_templates("fixed")})


async def list_prompts_by_kind(request):
    try:
        return web.json_response({"items": _list_templates(str(request.query.get("kind") or "api"))})
    except Exception as error:
        return web.json_response({"error": str(error)}, status=400)


async def read_prompt_template(request):
    try:
        content = _read_template(str(request.query.get("kind") or ""), request.query.get("name"))
        return web.json_response({"content": content})
    except FileNotFoundError as error:
        return web.json_response({"error": str(error)}, status=404)
    except Exception as error:
        return web.json_response({"error": str(error)}, status=400)


async def save_prompt_template(request):
    try:
        payload = await request.json()
        kind = str(payload.get("kind") or "")
        name = _write_template(kind, payload.get("name"), payload.get("content"))
        return web.json_response({"name": name, "templates": _list_templates(kind)})
    except Exception as error:
        return web.json_response({"error": str(error)}, status=400)


async def optimize_prompt(request):
    request_id = ""
    try:
        payload = await request.json()
        request_id = str(payload.get("request_id") or "")
        task = asyncio.create_task(_run_prompt_optimization(payload))
        if request_id:
            previous = _ACTIVE_REQUESTS.pop(request_id, None)
            if previous is not None:
                previous.cancel()
            _ACTIVE_REQUESTS[request_id] = task
        return web.json_response({"prompt": await task})
    except asyncio.CancelledError:
        return web.json_response({"error": "提示词优化已取消"}, status=499)
    except Exception as error:
        return web.json_response({"error": str(error)}, status=400)
    finally:
        if request_id:
            _ACTIVE_REQUESTS.pop(request_id, None)


async def cancel_prompt_optimization(request):
    payload = await request.json()
    task = _ACTIVE_REQUESTS.pop(str(payload.get("request_id") or ""), None)
    if task is not None:
        task.cancel()
    return web.json_response({"cancelled": task is not None})


def register_prompt_optimizer_routes() -> bool:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return True
    instance = getattr(PromptServer, "instance", None)
    if instance is None:
        return False
    routes = instance.routes

    prefixes = [
        "/nanko/image-workbench/prompt-optimizer",
        "/nanko/optimizer",
    ]
    for prefix in prefixes:
        routes.post(f"{prefix}/optimize")(optimize_prompt)
        routes.post(f"{prefix}/cancel")(cancel_prompt_optimization)
        routes.get(f"{prefix}/templates")(list_prompt_templates)
        routes.get(f"{prefix}/fixed")(list_fixed_prompts)
        routes.get(f"{prefix}/list")(list_prompts_by_kind)
        routes.get(f"{prefix}/template")(read_prompt_template)
        routes.post(f"{prefix}/template")(save_prompt_template)

    _ROUTES_REGISTERED = True
    return True


register_prompt_optimizer_routes()
