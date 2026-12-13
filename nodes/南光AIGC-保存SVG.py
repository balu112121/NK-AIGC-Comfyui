# -*- coding: utf-8 -*-
# NK-AIGC-Comfyui/nodes/南光AIGC-保存SVG.py
#
# 南光AIGC-保存SVG（子节点）
# ---------------------------------------------------------------
# 位置：接在「南光AIGC-图像转矢量SVG」的输出端 SVG 之后。
# 职责：把上游传来的 SVG 源码落盘成 .svg 文件，并可选导出同名 PNG 位图，
#       同时在节点面板里直接渲染出矢量效果，方便肉眼确认。
#
# 设计取向（与合集内其他节点保持一致）：
#   1. 只用 ComfyUI 原生配置（INPUT_TYPES / RETURN_TYPES / CATEGORY），不引入自定义类型；
#   2. 存盘走 folder_paths.get_save_image_path，编号规则与 ComfyUI 原生「保存图像」完全一致，
#      同前缀自动递增，绝不覆盖已有文件；
#   3. PNG 导出是可选项，且不绑定单一渲染库：按 PyMuPDF → cairosvg → svglib 顺序降级，
#      Windows 上 cairosvg 常因缺 libcairo-2.dll 而失败，所以不能只依赖它；
#   4. PNG 失败不连累 SVG —— 矢量文件已经写好了，不该因为位图渲染不了就整体报错。
#
# 输出端：文件路径（STRING）。关闭「保存文件」时输出空字符串，表示本次只做了预览。

import os
import re
import json
import time
import xml.etree.ElementTree as ElementTree

import folder_paths


_节点名 = "南光AIGC-保存SVG"
_默认前缀 = "NK_SVG"


# ══════════════════════════════════════════════════════════════
# 一、输入文本处理
# ══════════════════════════════════════════════════════════════


def _取SVG文本(原文: str, 容错: bool) -> str:
    """从上游输入里隔离出单个完整的 <svg>…</svg> 文档。

    「容错修复」只控制两件宽松处理：剥掉 markdown 代码块标记、补 xmlns 声明。
    截取 <svg> 标签本身是必要动作而非容错——上游可能把 SVG 包在说明文字里。
    """
    text = (原文 or "").strip()
    if not text:
        raise RuntimeError(
            f"「{_节点名}」没有收到 SVG 内容。\n"
            f"请把「南光AIGC-图像转矢量SVG」的输出端 SVG 连到本节点的 SVG 输入端，"
            f"并确认上游节点已经成功执行过一次。"
        )

    if 容错:
        # 个别节点/手写文本会把源码包在 ```svg 代码块里
        text = re.sub(r"^```(?:svg|xml)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    命中 = re.search(r"<svg\b.*?</svg>", text, flags=re.DOTALL | re.IGNORECASE)
    if 命中 is None:
        raise RuntimeError(
            f"「{_节点名}」收到的内容里没有完整的 <svg>…</svg>，无法保存。\n"
            f"常见原因：上游生成被截断（标签没闭合）、或传进来的不是 SVG 文本。\n"
            f"收到片段：{text[:300]}"
        )

    svg = 命中.group(0)

    if 容错:
        # 模型经常省略 xmlns：浏览器能容错，但单独打开 .svg 文件时会解析失败
        起始 = svg[: svg.find(">") + 1]
        if "xmlns=" not in 起始:
            svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)

    return svg


def _读尺寸(树: ElementTree.Element) -> tuple[int, int]:
    """优先读 width/height，读不到退回 viewBox，都没有就按 1024 处理。"""

    def _数值(raw: str | None) -> float | None:
        if not raw:
            return None
        命 = re.match(r"\s*([0-9.]+)", str(raw))
        return float(命.group(1)) if 命 else None

    宽 = _数值(树.get("width"))
    高 = _数值(树.get("height"))
    if 宽 and 高 and 宽 > 0 and 高 > 0:
        return int(round(宽)), int(round(高))

    视框 = 树.get("viewBox") or 树.get("viewbox")
    if 视框:
        段 = re.split(r"[,\s]+", 视框.strip())
        if len(段) == 4:
            try:
                视宽, 视高 = float(段[2]), float(段[3])
                if 视宽 > 0 and 视高 > 0:
                    return int(round(视宽)), int(round(视高))
            except ValueError:
                pass

    return 1024, 1024


def _解析(svg: str) -> tuple[int, int, int]:
    """校验 XML 合法性，返回（宽, 高, 元素数）。元素数用于面板上的体量提示。"""
    try:
        树 = ElementTree.fromstring(svg)
    except ElementTree.ParseError as error:
        raise RuntimeError(
            f"「{_节点名}」收到的 SVG 不是合法 XML：{error}\n"
            f"通常是标签未闭合或属性引号异常。可尝试开启「容错修复」重新执行，"
            f"或回到上游降低温度、换更简单的源图重新生成。"
        ) from error

    宽, 高 = _读尺寸(树)
    元素数 = max(0, sum(1 for _ in 树.iter()) - 1)
    return 宽, 高, 元素数


# ══════════════════════════════════════════════════════════════
# 二、落盘
# ══════════════════════════════════════════════════════════════


def _写盘(svg: str, 前缀: str, 目录: str, 宽: int, 高: int) -> dict:
    """按 ComfyUI 原生编号规则写 .svg，返回 /view 需要的描述与绝对路径。"""
    完整目录, 名称, 序号, 子目录, _ = folder_paths.get_save_image_path(
        前缀 or _默认前缀, 目录, 宽, 高
    )
    os.makedirs(完整目录, exist_ok=True)

    文件名 = f"{名称}_{序号:05}_.svg"
    路径 = os.path.join(完整目录, 文件名)

    # 补 XML 声明：双击打开时浏览器/Illustrator 才按 UTF-8 解析中文
    正文 = svg if svg.lstrip().startswith("<?xml") else (
        '<?xml version="1.0" encoding="UTF-8"?>\n' + svg
    )
    with open(路径, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(正文)

    return {
        "filename": 文件名,
        "subfolder": 子目录,
        "filepath": 路径,
        "bytes": os.path.getsize(路径),
    }


# ══════════════════════════════════════════════════════════════
# 三、PNG 导出（多后端降级）
# ══════════════════════════════════════════════════════════════


def _铺背景(路径: str, 背景: str) -> None:
    """透明底不做处理；白/黑则合成实色并去掉 alpha 通道。"""
    if 背景 == "透明":
        return
    from PIL import Image

    衬色 = (255, 255, 255) if 背景 == "白色" else (0, 0, 0)
    with Image.open(路径) as 图:
        底 = Image.new("RGBA", 图.size, 衬色 + (255,))
        底.alpha_composite(图.convert("RGBA"))
        底.convert("RGB").save(路径, "PNG")


def _用PyMuPDF(svg: str, 目标: str, 宽: int) -> None:
    """首选后端。PyMuPDF 自带 MuPDF，不依赖系统库，Windows 上最省心。"""
    import fitz

    文档 = fitz.open(stream=svg.encode("utf-8"), filetype="svg")
    try:
        页 = 文档[0]
        缩放 = (宽 / 页.rect.width) if (宽 > 0 and 页.rect.width > 0) else 1.0
        位图 = 页.get_pixmap(matrix=fitz.Matrix(缩放, 缩放), alpha=True)
        位图.save(目标)
    finally:
        文档.close()


def _用cairosvg(svg: str, 目标: str, 宽: int) -> None:
    import cairosvg

    cairosvg.svg2png(
        bytestring=svg.encode("utf-8"),
        write_to=目标,
        output_width=int(宽) if 宽 else None,
    )


def _用svglib(svg: str, 目标: str, 宽: int, 背景: str) -> None:
    import io

    from reportlab.graphics import renderPM
    from svglib.svglib import svg2rlg

    图形 = svg2rlg(io.StringIO(svg))
    if 图形 is None:
        raise RuntimeError("svglib 无法解析该 SVG")

    if 宽 > 0 and getattr(图形, "width", 0):
        比例 = 宽 / 图形.width
        图形.scale(比例, 比例)
        图形.width *= 比例
        图形.height *= 比例

    renderPM.drawToFile(图形, 目标, fmt="PNG", bg=0xFFFFFF if 背景 == "白色" else None)


def _导出PNG(svg: str, 目标: str, 宽: int, 背景: str) -> str:
    """按可用性依次尝试，返回实际生效的后端名。全部不可用才抛错。"""
    失败 = []
    候选 = (
        ("PyMuPDF", lambda: _用PyMuPDF(svg, 目标, 宽)),
        ("cairosvg", lambda: _用cairosvg(svg, 目标, 宽)),
        ("svglib", lambda: _用svglib(svg, 目标, 宽, 背景)),
    )

    for 名称, 执行 in 候选:
        try:
            执行()
            if not os.path.exists(目标) or os.path.getsize(目标) == 0:
                raise RuntimeError("执行完毕但没有生成文件")
            _铺背景(目标, 背景)
            return 名称
        except Exception as error:
            失败.append(f"{名称}: {type(error).__name__}: {error}")

    raise RuntimeError(
        "PNG 导出失败，环境里没有可用的 SVG 渲染后端：\n  "
        + "\n  ".join(失败)
        + "\n可任选其一安装：pip install PyMuPDF（推荐，自带二进制）"
        "\n                pip install cairosvg（Windows 还需额外安装 libcairo-2.dll）"
    )


# ══════════════════════════════════════════════════════════════
# 四、节点本体
# ══════════════════════════════════════════════════════════════


class NK_AIGC_SaveSVG:
    """南光AIGC-保存SVG"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "SVG": ("STRING", {
                    "forceInput": True,
                    "tooltip": "接「南光AIGC-图像转矢量SVG」的输出端 SVG。"
                               "只提供连线口，不带输入框，避免手打上万字符的源码",
                }),
                "文件前缀": ("STRING", {
                    "default": _默认前缀,
                    "multiline": False,
                    "tooltip": "保存到 output/svg 的文件名前缀。同前缀自动递增编号"
                               "（如 NK_SVG_00001_.svg），不会覆盖已有文件",
                }),
                "保存文件": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "写入 ComfyUI/output/svg。关闭则只在 temp 留一份预览，"
                               "输出端的文件路径为空字符串",
                }),
                "同时导出PNG": ("BOOLEAN", {
                    "default": False,
                    "tooltip": "在 SVG 旁边多存一张同名 PNG 位图，方便直接发图或贴到图文里。"
                               "按 PyMuPDF → cairosvg → svglib 顺序自动选后端",
                }),
                "PNG宽度": ("INT", {
                    "default": 2048, "min": 64, "max": 8192, "step": 64,
                    "tooltip": "PNG 的像素宽度，高度按 SVG 原始宽高比自动计算。"
                               "SVG 本身是矢量，放大不糊，按用途定尺寸即可",
                }),
                "PNG背景": (["透明", "白色", "黑色"], {
                    "default": "透明",
                    "tooltip": "PNG 底衬颜色。透明 = 保留 alpha 通道；"
                               "白/黑 = 铺一层实色并去掉透明通道",
                }),
                "容错修复": ("BOOLEAN", {
                    "default": True,
                    "tooltip": "自动剥掉 markdown 代码块标记、补 xmlns 与 XML 声明。"
                               "输入来自非本插件的 SVG 文本时建议保持开启",
                }),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("文件路径",)
    FUNCTION = "保存"
    CATEGORY = "南光AIGC/矢量"
    OUTPUT_NODE = True

    def 保存(
        self,
        SVG,
        文件前缀="NK_SVG",
        保存文件=True,
        同时导出PNG=False,
        PNG宽度=2048,
        PNG背景="透明",
        容错修复=True,
    ):
        起点 = time.time()

        svg = _取SVG文本(SVG, bool(容错修复))
        宽, 高, 元素数 = _解析(svg)

        # ── SVG 落盘 ──────────────────────────────────────────
        if 保存文件:
            目标目录 = os.path.join(folder_paths.get_output_directory(), "svg")
            落盘 = _写盘(svg, 文件前缀, 目标目录, 宽, 高)
            # get_save_image_path 返回的子目录是相对目标目录的，这里补上 svg 这一层，
            # /view 路由才能正确定位到 output/svg
            预览子目录 = "/".join([段 for 段 in ("svg", 落盘["subfolder"]) if 段])
            预览 = {
                "filename": 落盘["filename"],
                "subfolder": 预览子目录,
                "type": "output",
            }
            文件路径 = os.path.abspath(落盘["filepath"])
        else:
            目标目录 = folder_paths.get_temp_directory()
            落盘 = _写盘(svg, f"{文件前缀 or _默认前缀}_preview", 目标目录, 宽, 高)
            预览 = {
                "filename": 落盘["filename"],
                "subfolder": 落盘["subfolder"],
                "type": "temp",
            }
            文件路径 = ""

        # ── PNG 导出（失败不连累 SVG）────────────────────────
        png信息 = {"png": False, "png_path": "", "png_backend": "", "png_bytes": 0, "png_error": ""}
        if 同时导出PNG:
            png路径 = os.path.splitext(落盘["filepath"])[0] + ".png"
            try:
                后端 = _导出PNG(svg, png路径, int(PNG宽度), PNG背景)
                png信息 = {
                    "png": True,
                    "png_path": os.path.abspath(png路径),
                    "png_backend": 后端,
                    "png_bytes": os.path.getsize(png路径),
                    "png_error": "",
                }
            except Exception as error:
                png信息["png_error"] = str(error)
                print(f"[{_节点名}] \033[93m警告\033[0m PNG 导出失败（SVG 已正常保存）：{error}")

        # ── 回传前端 + 日志 ──────────────────────────────────
        状态 = {
            "preview": 预览,
            "filepath": 文件路径,
            "width": 宽,
            "height": 高,
            "elements": 元素数,
            "bytes": 落盘["bytes"],
            "saved": bool(保存文件),
            "elapsed": round(time.time() - 起点, 2),
            "time": int(time.time() * 1000),
            **png信息,
        }

        明细 = f"{预览['filename']} · {宽}×{高} · {元素数} 个元素 · {落盘['bytes'] / 1024:.1f}KB"
        if png信息["png"]:
            明细 += f" · PNG {png信息['png_bytes'] / 1024:.1f}KB（{png信息['png_backend']}）"
        print(f"[{_节点名}] 已保存 {明细}")

        return {
            "ui": {"nk_saved": [json.dumps(状态, ensure_ascii=False)]},
            "result": (文件路径,),
        }


NODE_CLASS_MAPPINGS = {"NK_AIGC_SaveSVG": NK_AIGC_SaveSVG}
NODE_DISPLAY_NAME_MAPPINGS = {"NK_AIGC_SaveSVG": "南光AIGC-保存SVG"}
