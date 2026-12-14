# NK-AIGC-Comfyui/nodes/南光AIGC-南光-聊天对话(API).py
import base64
import io
import json
import os
import urllib.error
import urllib.request
import wave

import numpy as np
import torch
from aiohttp import web
from PIL import Image
from server import PromptServer

ARK_CHAT_URL = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"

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

ENV_KEY_NAMES = ("ARK_API_KEY", "NK_AIGC_API_KEY", "VOLC_ARK_API_KEY")

SYSTEM_PROMPT = (
    "你是一位专业的双语文案与内容理解专家。请综合用户提供的参考文本、图像、音频或视频内容，"
    "结合用户在【对话需求】中写明的具体任务，进行专业、准确的解答与文案创作。"
    "最终输出必须同时包含中文版本与英文版本，两者内容对应、表达自然，"
    "中文在前、英文在后，用清晰的分隔线或标题区分，不要将中英文混杂在同一段落中。"
)


def _resolve_api_key(api_key) -> str:
    """优先取输入框/连线的值，其次读环境变量。"""
    key = api_key.strip() if isinstance(api_key, str) else ""
    if key:
        return key
    for name in ENV_KEY_NAMES:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _tensor_image_to_b64(tensor: torch.Tensor) -> str:
    arr = tensor[0].cpu().numpy()
    arr = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
    image = Image.fromarray(arr)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _audio_to_wav_b64(audio: dict) -> str:
    waveform = audio["waveform"]
    sample_rate = int(audio["sample_rate"])
    if waveform.dim() == 3:
        waveform = waveform[0]
    pcm = (waveform.cpu().numpy().T * 32767.0).astype(np.int16)
    channels = pcm.shape[1]
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm.tobytes())
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _extract_video_target(video):
    if isinstance(video, str):
        return video.strip() or None
    for attr in ("url", "file_path", "path", "filename"):
        value = getattr(video, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    if isinstance(video, dict):
        for key in ("url", "file_path", "path", "filename"):
            value = video.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _build_messages(user_text, text, image=None, audio=None, video=None):
    """构建发送给大模型的消息列表，严格区分需求与参考素材。"""
    content: list[dict] = []
    
    user_text = (user_text or "").strip()
    text = (text or "").strip()

    # 1. 优先添加用户编辑框里的【对话需求】
    if user_text:
        content.append({"type": "text", "text": f"【对话需求】\n{user_text}"})

    # 2. 添加连线传入的【参考文本】
    if text:
        content.append({"type": "text", "text": f"【参考文本】\n{text}"})

    # 3. 添加图片素材
    if image is not None:
        try:
            b64 = _tensor_image_to_b64(image)
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"},
            })
        except Exception as exc:
            content.append({"type": "text", "text": f"\n[图像输入已跳过：{exc}]"})

    # 4. 添加音频素材
    if audio is not None:
        try:
            b64 = _audio_to_wav_b64(audio)
            content.append({
                "type": "input_audio",
                "input_audio": {"data": b64, "format": "wav"},
            })
        except Exception as exc:
            content.append({"type": "text", "text": f"\n[音频输入已跳过：{exc}]"})

    # 5. 添加视频素材
    if video is not None:
        target = _extract_video_target(video)
        if target and target.startswith(("http://", "https://", "data:")):
            content.append({"type": "video_url", "video_url": {"url": target}})
        elif target:
            content.append({
                "type": "text",
                "text": f"\n[视频输入已跳过：本地路径 {target} 无法被云端读取，请改用公网 URL。]",
            })
        else:
            content.append({"type": "text", "text": "\n[视频输入已跳过：未提取到 URL。]"})

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]


def _call_ark(api_key, model, messages, timeout=120):
    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 4096,
    }
    request = urllib.request.Request(
        ARK_CHAT_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(raw).get("error", {}).get("message") or raw
        except Exception:
            message = raw
        raise RuntimeError(f"火山方舟 HTTP {exc.code}：{message[:3000]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接火山方舟：{exc.reason}") from exc

    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"API 响应缺少 choices：{json.dumps(data, ensure_ascii=False)[:2000]}")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content).strip()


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
                "model": (MODEL_PRESETS, {"default": MODEL_PRESETS[0]}),
                "user_text": ("STRING", {
                    "default": "解析图片",
                    "multiline": True,
                    "dynamicPrompts": False,
                    "tooltip": "填写你的对话需求，例如：请帮我解析图片，或写一段电商文案等。",
                }),
            },
            "optional": {
                "text": ("STRING", {
                    "forceInput": True,
                    "label": "文本",
                    "tooltip": "可选：连线传入的参考文本素材，会与需求一起提交。",
                }),
                "image": ("IMAGE", {"tooltip": "可选：视觉参考图像"}),
                "audio": ("AUDIO", {"tooltip": "可选：听觉参考音频（wav 上传）"}),
                "video": ("VIDEO", {"tooltip": "可选：动态参考视频（需公网 URL）"}),
                "api_key": ("STRING", {
                    "default": "",
                    "multiline": False,
                    "password": True,
                    "tooltip": (
                        "可直接填写，或连接「南光AIGC-API密钥」节点的输出端；"
                        "留空时读取环境变量 ARK_API_KEY / NK_AIGC_API_KEY / VOLC_ARK_API_KEY。"
                    ),
                }),
            },
        }

    def chat(
        self,
        model,
        user_text,
        text="",
        image=None,
        audio=None,
        video=None,
        api_key="",
    ):
        if not (user_text or "").strip() and not (text or "").strip():
            return ("[错误] 需求与参考文本不能同时为空，请填写 user_text 或连线传入 text。",)

        key = _resolve_api_key(api_key)
        if not key:
            return (
                "[错误] 未提供 API Key。请填写 api_key，或连接「南光AIGC-API密钥」节点，"
                "或设置环境变量 ARK_API_KEY。",
            )

        try:
            messages = _build_messages(user_text, text, image, audio, video)
            return (_call_ark(key, model, messages),)
        except Exception as exc:
            return (f"[南光AIGC-聊天对话(API)] 调用失败：{exc}",)


# ── 前端测试按钮的后端路由 ─────────────────────────────────────
@PromptServer.instance.routes.post("/nk_aigc/chat/test_key")
async def nk_aigc_chat_test_key(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "无效的 JSON"}, status=400)

    key = _resolve_api_key(payload.get("api_key") or "")
    model = (payload.get("model") or MODEL_PRESETS[0]).strip()
    if not key:
        return web.json_response(
            {"ok": False, "error": "API Key 为空（也检查环境变量）"}, status=200
        )

    body = {
        "model": model,
        "messages": [{"role": "user", "content": "只回复 OK"}],
        "max_tokens": 8,
    }
    request = urllib.request.Request(
        ARK_CHAT_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
        return web.json_response({"ok": True, "model": data.get("model", model)})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            message = json.loads(raw).get("error", {}).get("message") or raw
        except Exception:
            message = raw
        return web.json_response(
            {"ok": False, "error": f"HTTP {exc.code}: {message}"}, status=200
        )
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=200)


# ── 注册映射 ──────────────────────────────────────────────────
NODE_CLASS_MAPPINGS = {
    "NK_AIGC_ChatDialogueAPI": NK_AIGC_ChatDialogueAPI,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NK_AIGC_ChatDialogueAPI": "南光AIGC-南光-聊天对话(API)",
}