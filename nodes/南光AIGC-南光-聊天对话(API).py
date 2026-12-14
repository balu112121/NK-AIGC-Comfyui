# nodes/南光AIGC-南光-聊天对话(API).py
import base64
import io
import json
import urllib.error
import urllib.request
import wave

import numpy as np
import torch
from aiohttp import web
from PIL import Image
from server import PromptServer

ARK_API_BASE = "https://ark.cn-beijing.volces.com/api/v3"
ARK_CHAT_URL = f"{ARK_API_BASE}/chat/completions"

MODEL_PRESETS = [
    "doubao-seed-2-1-lite-260915",
    "doubao-seed-2-1-turbo-260628",
    "doubao-seed-2-1-pro-260915",
    "glm-5-4-261123",
    "glm-5-3-flash-260828",
    "kimi-k3-1-pro-261024",
    "deepseek-v4-1-flash-economy-261017",
    "deepseek-v4-1-flash-261017",
    "deepseek-v4-pro-ga-260813",
    "deepseek-v4-flash-ga-260731",
]

SYSTEM_PROMPT = (
    "你是一位专业的双语文案与内容理解专家。请综合用户提供的文本、图像、音频或视频内容，"
    "结合用户在 user_text 中写明的具体需求，进行专业、准确的解答与文案创作。"
    "最终输出必须同时包含中文版本与英文版本，两者内容对应、表达自然，"
    "中文在前、英文在后，用清晰的分隔线或标题区分，不要将中英文混杂在同一段落中。"
)


# ── 张量 / 媒体 → 火山方舟可接受的 Base64 或 URL ──────────────

def _tensor_image_to_b64(tensor: torch.Tensor) -> str:
    """ComfyUI IMAGE: [B,H,W,C] float 0-1 → PNG base64"""
    arr = tensor[0].cpu().numpy()
    arr = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
    img = Image.fromarray(arr)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _audio_to_wav_b64(audio: dict) -> str:
    """ComfyUI AUDIO: {"waveform": [B,C,S] float, "sample_rate": int} → wav base64"""
    waveform = audio["waveform"]
    sample_rate = int(audio["sample_rate"])
    if waveform.dim() == 3:
        waveform = waveform[0]  # [C, S]
    pcm = (waveform.cpu().numpy().T * 32767.0).astype(np.int16)  # [S, C]
    channels = pcm.shape[1]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _video_to_url_or_b64(video) -> str | None:
    """尽量从 ComfyUI VIDEO 对象中提取公网 URL / 本地路径 / base64；失败返回 None。"""
    if isinstance(video, str):
        return video.strip() or None
    # 常见属性尝试
    for attr in ("url", "file_path", "path", "filename"):
        value = getattr(video, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    # 某些实现会给出 dict
    if isinstance(video, dict):
        for key in ("url", "file_path", "path", "filename"):
            value = video.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _build_messages(
    user_text: str,
    image: torch.Tensor | None,
    audio: dict | None,
    video,
) -> list[dict]:
    user_content: list[dict] = [{"type": "text", "text": user_text}]

    if image is not None:
        try:
            b64 = _tensor_image_to_b64(image)
            user_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"},
            })
        except Exception as exc:
            user_content.append({
                "type": "text",
                "text": f"\n[提示：图像输入未能转换为 API 格式，已跳过。原因：{exc}]",
            })

    if audio is not None:
        try:
            b64 = _audio_to_wav_b64(audio)
            user_content.append({
                "type": "input_audio",
                "input_audio": {"data": b64, "format": "wav"},
            })
        except Exception as exc:
            user_content.append({
                "type": "text",
                "text": f"\n[提示：音频输入未能转换为 API 格式，已跳过。原因：{exc}]",
            })

    if video is not None:
        target = _video_to_url_or_b64(video)
        if target:
            # 如果是公网 URL 或 data: 开头，直接作为 video_url.url
            if target.startswith(("http://", "https://", "data:")):
                user_content.append({
                    "type": "video_url",
                    "video_url": {"url": target},
                })
            else:
                # 本地路径无法被云端直接读取，给出提示
                user_content.append({
                    "type": "text",
                    "text": (
                        f"\n[提示：视频输入为本地路径 `{target}`，火山方舟无法直接读取本地文件。"
                        "请改用公网可访问 URL，或先通过 ComfyUI 视频节点导出后再以 URL 方式传入。]"
                    ),
                })
        else:
            user_content.append({
                "type": "text",
                "text": "\n[提示：视频输入未能提取出 URL 或路径，已跳过视频模态。]",
            })

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def _call_ark(api_key: str, model: str, messages: list[dict], timeout: int = 120) -> str:
    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 4096,
    }
    req = urllib.request.Request(
        ARK_CHAT_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError(f"API 返回中没有 choices：{json.dumps(data, ensure_ascii=False)[:2000]}")
        content = choices[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "\n".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        return str(content).strip()
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(raw).get("error", {}).get("message") or raw
        except Exception:
            msg = raw
        raise RuntimeError(f"火山方舟 HTTP {exc.code}：{msg[:3000]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接火山方舟：{exc.reason}") from exc


# ── 节点定义 ──────────────────────────────────────────────────

class NK_AIGC_ChatDialogueAPI:
    CATEGORY = "南光AIGC/文案"
    FUNCTION = "chat"
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("双语文案",)
    OUTPUT_NODE = False

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "api_key": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "password": True,
                    "tooltip": "火山方舟 API Key，建议保存在工作流外部或使用环境变量。",
                }),
                "model": (MODEL_PRESETS, {"default": MODEL_PRESETS[0]}),
                "user_text": ("STRING", {
                    "default": (
                        "请根据我提供的素材，写一段面向电商详情页的双语文案，"
                        "中文在前、英文在后，语气专业且有吸引力。"
                    ),
                    "multiline": True,
                    "dynamicPrompts": False,
                }),
            },
            "optional": {
                "image": ("IMAGE", {"tooltip": "可选：作为视觉参考的图像"}),
                "audio": ("AUDIO", {"tooltip": "可选：作为听觉参考的音频"}),
                "video": ("VIDEO", {"tooltip": "可选：作为动态参考的视频（优先使用公网 URL）"}),
            },
        }

    def chat(
        self,
        api_key: str,
        model: str,
        user_text: str,
        image=None,
        audio=None,
        video=None,
    ):
        api_key = (api_key or "").strip()
        user_text = (user_text or "").strip()

        if not api_key:
            return ("[错误] 请填写火山方舟 API Key。",)
        if not user_text:
            return ("[错误] 用户文本不能为空，请说明你希望模型完成的具体任务。",)

        try:
            messages = _build_messages(user_text, image, audio, video)
            result = _call_ark(api_key, model, messages)
            return (result,)
        except Exception as exc:
            return (f"[南光AIGC-聊天对话(API)] 调用失败：{exc}",)


# ── 节点内注册测试路由 ────────────────────────────────────────

@PromptServer.instance.routes.post("/nk_aigc/chat/test_key")
async def nk_aigc_chat_test_key(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    api_key = (payload.get("api_key") or "").strip()
    model = (payload.get("model") or MODEL_PRESETS[0]).strip()
    if not api_key:
        return web.json_response({"ok": False, "error": "API Key 为空"}, status=400)

    body = {
        "model": model,
        "messages": [{"role": "user", "content": "只回复 OK"}],
        "max_tokens": 8,
    }
    req = urllib.request.Request(
        ARK_CHAT_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return web.json_response({"ok": True, "model": data.get("model", model)})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(raw).get("error", {}).get("message") or raw
        except Exception:
            msg = raw
        return web.json_response({"ok": False, "error": f"HTTP {exc.code}: {msg}"}, status=200)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=200)


NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ChatDialogueAPI": NK_AIGC_ChatDialogueAPI,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ChatDialogueAPI": "南光AIGC-南光-聊天对话(API)",
}