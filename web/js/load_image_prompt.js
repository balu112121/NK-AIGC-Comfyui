// NK-AIGC-Comfyui/web/js/load_image_prompt.js

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_TYPE = "NKLoadImageWithPrompt";
const EXT_NAME = "NK.AIGC.LoadImageWithPrompt";

// ── 工具：在节点上显示预览 ──────────────────────────────
function renderPreview(node, imageName) {
    if (!node._previewEl) {
        node._previewEl = document.createElement("div");
        node._previewEl.style.cssText = `
            width: 100%;
            min-height: 120px;
            max-height: 220px;
            overflow: hidden;
            border-radius: 6px;
            background: var(--comfy-input-bg, #1a1a1a);
            display: flex;
            align-items: center;
            justify-content: center;
            margin: 4px 0;
        `;
        const img = document.createElement("img");
        img.style.cssText = `
            max-width: 100%;
            max-height: 220px;
            object-fit: contain;
        `;
        node._previewEl.appendChild(img);
        node._previewImg = img;
    }

    if (!imageName) {
        node._previewImg.removeAttribute("src");
        node._previewImg.alt = "未选择图像";
        return;
    }

    node._previewImg.src = `/view?filename=${encodeURIComponent(imageName)}&type=input&subfolder=`;
    node._previewImg.alt = imageName;
}

// ── 工具：创建中文按钮 ──────────────────────────────────
function makeButton(label, onClick) {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.style.cssText = `
        width: 100%;
        padding: 6px 0;
        margin: 4px 0;
        border: 1px solid var(--border-color, #444);
        border-radius: 6px;
        background: var(--comfy-input-bg, #2a2a2a);
        color: var(--fg-color, #ddd);
        cursor: pointer;
        font-size: 13px;
    `;
    btn.onmouseenter = () => btn.style.background = "var(--comfy-input-bg-hover, #3a3a3a)";
    btn.onmouseleave = () => btn.style.background = "var(--comfy-input-bg, #2a2a2a)";
    btn.onclick = onClick;
    return btn;
}

// ── 扩展注册 ────────────────────────────────────────────
app.registerExtension({
    name: EXT_NAME,

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;

        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            const node = this;

            // 等待 widget 就绪
            requestAnimationFrame(() => {
                const imageWidget = node.widgets?.find((w) => w.name === "image");
                
                // ── 把所有原生控件的英文名汉化 ──────────────
                node.widgets?.forEach(w => {
                    if (w.name === "image") w.label = "选择/输入图像";
                    if (w.name === "enable_reverse") w.label = "开启反推提示词";
                    if (w.name === "api_key") w.label = "API 密钥";
                    if (w.name === "deepseek_model") w.label = "视觉模型";
                });

                // ── 在节点上插入 DOM 容器 ──────────────────
                node._uiContainer = document.createElement("div");
                node._uiContainer.style.cssText = `
                    padding: 4px;
                    display: flex;
                    flex-direction: column;
                    gap: 4px;
                `;

                // ① 选择图像按钮
                const selectBtn = makeButton("📂 选择图像", () => {
                    // 触发 ComfyUI 原生文件选择
                    const input = document.createElement("input");
                    input.type = "file";
                    input.accept = "image/png,image/jpeg,image/webp,image/bmp";
                    input.onchange = async (e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        const body = new FormData();
                        body.append("image", file);
                        body.append("overwrite", "true");
                        try {
                            const resp = await api.fetchApi("/upload/image", {
                                method: "POST",
                                body,
                            });
                            const data = await resp.json();
                            const name = data.name || file.name;
                            if (imageWidget) {
                                imageWidget.value = name;
                                imageWidget.callback?.(name);
                            }
                            renderPreview(node, name);
                            node.setDirtyCanvas(true, true);
                        } catch (err) {
                            console.error("[NK-AIGC] 上传失败", err);
                        }
                    };
                    input.click();
                });

                // ② 预览窗口
                node._previewEl = null;

                node._uiContainer.appendChild(selectBtn);
                node.addDOMWidget("nk_image_ui", "NKImageUI", node._uiContainer);

                // ── 监听 image widget 变化，刷新预览 ──────
                if (imageWidget) {
                    const origCallback = imageWidget.callback;
                    imageWidget.callback = function (value, ...args) {
                        origCallback?.apply(this, [value, ...args]);
                        renderPreview(node, value);
                    };
                    // 初始渲染
                    renderPreview(node, imageWidget.value);
                }
            });
        };

        // ── 节点尺寸自适应 ──────────────────────────────
        const onResize = nodeType.prototype.onResize;
        nodeType.prototype.onResize = function (size) {
            onResize?.apply(this, arguments);
            if (this._uiContainer) {
                this._uiContainer.style.width = `${size[0] - 16}px`;
            }
        };
    },

    // ── 接收 Python 端发来的 Toast 消息 ──────────────────
    setup() {
        api.addEventListener("nk_aigc_toast", (event) => {
            const { type, message } = event.detail || {};
            if (type === "error" && message) {
                console.warn("[NK-AIGC]", message);
                // 可选：在画布上显示简短 toast
                if (app.extensionManager?.toast) {
                    app.extensionManager.toast.add({
                        severity: "error",
                        summary: "南光AIGC",
                        detail: message,
                        life: 6000,
                    });
                }
            }
        });
    },
});