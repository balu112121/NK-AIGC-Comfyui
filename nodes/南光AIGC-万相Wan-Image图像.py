import torch
import numpy as np
import base64
import io
import os
import asyncio
from PIL import Image

import aiohttp

CATEGORY = "南光AIGC/万相"

# ── 尺寸映射（宽*高） ─────────────────────────
_RATIO_SIZE_MAP = {
    "3:4":  {"wan2.5": "960*1280",  "wan2.7": "1152*1536"},
    "1:1":  {"wan2.5": "1024*1024", "wan2.7": "1024*1024"},
    "4:3":  {"wan2.5": "1280*960",  "wan2.7": "1536*1152"},
    "16:9": {"wan2.5": "1280*720",  "wan2.7": "1280*720"},
    "9:16": {"wan2.5": "720*1280",  "wan2.7": "720*1280"},
}

# ── DashScope 端点 ────────────────────────────
# wan2.7-image：同步调用端点（multimodal-generation）
_SYNC_ENDPOINT = (
    "https://dashscope.aliyuncs.com/api/v1/services/aigc/"
    "multimodal-generation/generation"
)
# wan2.5-i2i-preview：异步调用端点（image-synthesis）
_ASYNC_ENDPOINT = (
    "https://dashscope.aliyuncs.com/api/v1/services/aigc/"
    "image2image/image-synthesis"
)
_TASK_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/tasks/{task_id}"


def _tensor_to_data_url(tensor: torch.Tensor) -> str:
    """ComfyUI IMAGE 张量 → data:image/png;base64,..."""
    if tensor.dim() == 4:
        tensor = tensor[0]
    arr = (tensor.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    image = Image.fromarray(arr, mode="RGB")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64}"


async def _data_url_to_tensor(data_url: str) -> torch.Tensor:
    """data URL 或 http URL → ComfyUI IMAGE 张量"""
    if data_url.startswith("data:"):
        _, b64 = data_url.split(",", 1)
        raw = base64.b64decode(b64)
    else:
        async with aiohttp.ClientSession() as session:
            async with session.get(data_url) as resp:
                raw = await resp.read()
    image = Image.open(io.BytesIO(raw)).convert("RGB")
    arr = np.array(image).astype(np.float32) / 255.0
    return torch.from_numpy(arr).unsqueeze(0)


def _resolve_api_key(widget_key: str) -> str:
    key = (widget_key or "").strip()
    return key or os.environ.get("DASHSCOPE_API_KEY", "").strip()


def _raise_if_arrearage(data: dict):
    if data.get("code") == "Arrearage":
        raise RuntimeError(
            "阿里云账户已欠费或余额不足，万相 API 无法调用。\n"
            "请前往阿里云费用与成本控制台充值：\n"
            "https://billing-cost.console.aliyun.com/fortune/fund-management/recharge"
        )


async def _post_json(
    session: aiohttp.ClientSession, url: str, headers: dict, payload: dict
) -> tuple[int, dict]:
    async with session.post(url, headers=headers, json=payload) as resp:
        try:
            data = await resp.json()
        except Exception:
            text = await resp.text()
            raise RuntimeError(f"HTTP {resp.status}，响应不是 JSON：{text[:500]}")
        return resp.status, data


async def _call_sync(
    session: aiohttp.ClientSession,
    api_key: str,
    payload: dict,
) -> dict:
    """同步调用 multimodal-generation 端点（wan2.7-image）。"""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        # 同步调用：不携带 X-DashScope-Async
    }
    status, data = await _post_json(session, _SYNC_ENDPOINT, headers, payload)
    _raise_if_arrearage(data)
    if status != 200:
        msg = str(data.get("message", "")).casefold()
        if "asynchronous" in msg:
            raise RuntimeError(
                f"同步端点返回了异步错误，这通常意味着账户或模型权限异常。\n"
                f"响应: {data}\n"
                f"建议检查百炼控制台中 wan2.7-image 模型的调用权限。"
            )
        if data.get("code") == "AllocationQuota.FreeTierOnly":
            raise RuntimeError(
                "当前模型的免费额度已用尽，且开启了“免费额度用完即停”。\n"
                "解决方案：① 前往百炼控制台关闭该开关以转为付费使用；"
                "② 或切换至其他仍有免费额度的模型。"
            )
        raise RuntimeError(f"同步调用失败 HTTP {status}: {data}")
    return data


async def _call_async_and_poll(
    session: aiohttp.ClientSession,
    api_key: str,
    payload: dict,
) -> dict:
    """异步调用并轮询（wan2.5-i2i-preview）。"""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    status, submit_data = await _post_json(session, _ASYNC_ENDPOINT, headers, payload)
    _raise_if_arrearage(submit_data)
    if status != 200:
        msg = str(submit_data.get("message", "")).casefold()
        if "asynchronous" in msg:
            raise RuntimeError(
                "当前账户或 API Key 不支持异步调用，而 wan2.5-i2i-preview "
                "的 HTTP 接口官方强制要求异步，因此无法使用该模型。\n"
                "建议：① 在百炼控制台确认账户已开通万相异步调用权限；"
                "② 或切换到 wan2.7-image 同步模型。"
            )
        if submit_data.get("code") == "AllocationQuota.FreeTierOnly":
            raise RuntimeError(
                "当前模型的免费额度已用尽，且开启了“免费额度用完即停”。\n"
                "解决方案：① 前往百炼控制台关闭该开关以转为付费使用；"
                "② 或切换至其他仍有免费额度的模型。"
            )
        raise RuntimeError(f"异步提交失败 HTTP {status}: {submit_data}")

    task_id = submit_data.get("output", {}).get("task_id")
    if not task_id:
        raise RuntimeError(f"异步响应缺少 task_id: {submit_data}")

    poll_url = _TASK_ENDPOINT.format(task_id=task_id)
    for _ in range(120):  # 最多等待约 10 分钟
        await asyncio.sleep(5)
        async with session.get(poll_url, headers=headers) as resp:
            task_data = await resp.json()
        status_text = task_data.get("output", {}).get("task_status")
        if status_text == "SUCCEEDED":
            return task_data
        if status_text in {"FAILED", "CANCELED", "UNKNOWN"}:
            output = task_data.get("output", {})
            code = output.get("code", "")
            message = output.get("message", "")
            if code == "InvalidParameter" and "images list length" in message:
                raise RuntimeError(
                    f"wan2.5-i2i-preview 图像数量不符合要求：{message}\n"
                    f"该模型要求输入 1~3 张参考图像。"
                )
            raise RuntimeError(f"异步任务失败: {task_data}")
    raise TimeoutError("万相异步任务轮询超时")


class NKWanImageNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": (
                    "STRING",
                    {
                        "default": (
                            "南光AIGC丨AI绘画提示词、模型、图像、音频、"
                            "视频、工作流定制，节点软件开发服务。"
                        ),
                        "multiline": True,
                    },
                ),
                "api_key": (
                    "STRING",
                    {"default": "", "password": True},
                ),
                "ratio": (
                    ["3:4", "1:1", "4:3", "16:9", "9:16"],
                    {"default": "3:4"},
                ),
                "num_images": (
                    "INT",
                    {"default": 1, "min": 1, "max": 4},
                ),
                "model": (
                    [
                        "wan2.7-image",
                        "wan2.5-i2i-preview",
                    ],
                    {"default": "wan2.7-image"},
                ),
            },
            "optional": {},
        }

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "generate"
    CATEGORY = CATEGORY

    async def generate(
        self,
        prompt: str,
        api_key: str,
        ratio: str,
        num_images: int,
        model: str,
        **kwargs,
    ):
        key = _resolve_api_key(api_key)
        if not key:
            raise RuntimeError(
                "请填写 API 密钥，或设置环境变量 DASHSCOPE_API_KEY。"
            )

        # 收集动态图像输入
        image_tensors = []
        for i in range(1, 11):
            img = kwargs.get(f"image_{i}")
            if img is not None:
                image_tensors.append(img)
        data_urls = [_tensor_to_data_url(t) for t in image_tensors]

        # 尺寸
        is_wan25 = model.startswith("wan2.5")
        size_key = "wan2.5" if is_wan25 else "wan2.7"
        size = _RATIO_SIZE_MAP.get(ratio, _RATIO_SIZE_MAP["3:4"])[size_key]

        # ── wan2.5-i2i-preview 强制校验：必须有 1~3 张图像 ──
        if is_wan25:
            if not data_urls:
                raise RuntimeError(
                    "wan2.5-i2i-preview 是图像编辑模型，必须提供至少 1 张参考图像。\n"
                    "请将图像连接到节点的“图像1”端口（最多支持 3 张）。"
                )
            if len(data_urls) > 3:
                raise RuntimeError(
                    f"wan2.5-i2i-preview 最多支持 3 张参考图像，当前提供了 {len(data_urls)} 张。\n"
                    "请减少连接的图像数量后重试。"
                )

        # 构建 payload
        if is_wan25:
            payload = {
                "model": model,
                "input": {"prompt": prompt, "images": data_urls},
                "parameters": {"size": size, "n": num_images},
            }
        else:
            content = [{"image": url} for url in data_urls]
            content.append({"text": prompt})

            params = {
                "size": size,
                "n": num_images,
                "watermark": False,
            }
            if not data_urls:  # 无图像输入 → 纯文生图
                params["enable_interleave"] = True

            payload = {
                "model": model,
                "input": {"messages": [{"role": "user", "content": content}]},
                "parameters": params,
            }

        # 根据模型选择调用方式
        async with aiohttp.ClientSession() as session:
            if is_wan25:
                task_data = await _call_async_and_poll(session, key, payload)
            else:
                task_data = await _call_sync(session, key, payload)

        # ── 解析结果 ──
        output = task_data.get("output", {})
        result_urls = []

        # 同步 multimodal：output.choices[*].message.content[*].image
        for choice in output.get("choices", []):
            msg = choice.get("message", {})
            for part in msg.get("content", []):
                if isinstance(part, dict) and part.get("image"):
                    result_urls.append(part["image"])

        # 异步 image-synthesis：output.results[*].url
        if not result_urls:
            for item in output.get("results", []):
                if isinstance(item, dict) and item.get("url"):
                    result_urls.append(item["url"])

        if not result_urls:
            raise RuntimeError(f"未能从响应中解析出图像: {task_data}")

        tensors = []
        for url in result_urls:
            tensors.append(await _data_url_to_tensor(url))
        return (torch.cat(tensors, dim=0),)


NODE_CLASS_MAPPINGS = {"NKWanImageNode": NKWanImageNode}
NODE_DISPLAY_NAME_MAPPINGS = {
    "NKWanImageNode": "南光AIGC-万相Wan-Image图像"
}