import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_ID = "NK_AIGC_LoadImagePixelScale";
const PREVIEW_HEIGHT = 280;

function widgetByName(node, name) {
    return node.widgets?.find((widget) => widget.name === name);
}

function setWidgetLabel(widget, label) {
    if (!widget) return;
    widget.label = label;
    widget.options = { ...(widget.options || {}), label };
}

function parseImageLocation(value) {
    let name = String(value || "").trim();
    let type = "input";
    const annotation = name.match(/^(.*?)\s*\[(input|output|temp)\]$/);
    if (annotation) {
        name = annotation[1];
        type = annotation[2];
    }
    name = name.replace(/\\/g, "/");
    const separator = name.lastIndexOf("/");
    return {
        filename: separator >= 0 ? name.slice(separator + 1) : name,
        subfolder: separator >= 0 ? name.slice(0, separator) : "",
        type,
    };
}

function calculateTargetSize(width, height, megapixels, resolutionSteps) {
    const mp = Number(megapixels);
    const step = Math.max(1, Math.round(Number(resolutionSteps) || 1));
    if (!width || !height || !Number.isFinite(mp) || mp <= 0) return null;
    const scale = Math.sqrt((mp * 1024 * 1024) / (width * height));
    return {
        width: Math.max(step, Math.round((width * scale) / step) * step),
        height: Math.max(step, Math.round((height * scale) / step) * step),
    };
}

function showMessage(message, isError = false) {
    const toast = app.extensionManager?.toast;
    if (toast?.add) {
        toast.add({
            severity: isError ? "error" : "success",
            summary: "南光AIGC",
            detail: message,
            life: isError ? 6000 : 2500,
        });
    }
    if (isError) console.error(`[南光AIGC-加载图像(像素缩放）] ${message}`);
}

app.registerExtension({
    name: "NK.AIGC.LoadImagePixelScale",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_ID) return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            onNodeCreated?.apply(this, arguments);
            const node = this;

            requestAnimationFrame(() => {
                const imageWidget = widgetByName(node, "image");
                const methodWidget = widgetByName(node, "upscale_method");
                const megapixelsWidget = widgetByName(node, "megapixels");
                const stepsWidget = widgetByName(node, "resolution_steps");
                if (!imageWidget) return;

                setWidgetLabel(imageWidget, "图像");
                setWidgetLabel(methodWidget, "缩放算法");
                setWidgetLabel(megapixelsWidget, "目标总像素（百万像素）");
                setWidgetLabel(stepsWidget, "分辨率步进");

                let originalWidth = 0;
                let originalHeight = 0;
                let previewRevision = 0;

                const root = document.createElement("div");
                root.style.cssText = [
                    "box-sizing:border-box",
                    "width:100%",
                    "padding:8px",
                    "display:flex",
                    "flex-direction:column",
                    "gap:6px",
                    "color:var(--fg-color,inherit)",
                    "font-size:12px",
                ].join(";");

                const title = document.createElement("div");
                title.textContent = "预览图";
                title.style.cssText = "font-weight:600;line-height:18px;";
                root.appendChild(title);

                const previewBox = document.createElement("div");
                previewBox.style.cssText = [
                    "box-sizing:border-box",
                    "width:100%",
                    "height:190px",
                    "display:flex",
                    "align-items:center",
                    "justify-content:center",
                    "overflow:hidden",
                    "border:1px solid var(--border-color,rgba(127,127,127,.35))",
                    "border-radius:6px",
                    "background:var(--comfy-input-bg,rgba(127,127,127,.10))",
                ].join(";");
                root.appendChild(previewBox);

                const placeholder = document.createElement("span");
                placeholder.textContent = "请选择或上传图像";
                placeholder.style.cssText = "opacity:.65;padding:12px;text-align:center;";
                previewBox.appendChild(placeholder);

                const previewImage = document.createElement("img");
                previewImage.alt = "预览图";
                previewImage.style.cssText = [
                    "display:none",
                    "width:100%",
                    "height:100%",
                    "object-fit:contain",
                ].join(";");
                previewBox.appendChild(previewImage);

                const status = document.createElement("div");
                status.textContent = "尚未读取图像尺寸";
                status.style.cssText = "line-height:18px;opacity:.8;overflow-wrap:anywhere;";
                root.appendChild(status);

                const updateStatus = () => {
                    const target = calculateTargetSize(
                        originalWidth,
                        originalHeight,
                        megapixelsWidget?.value,
                        stepsWidget?.value,
                    );
                    if (!target) {
                        status.textContent = "尚未读取图像尺寸";
                        return;
                    }
                    const mp = Number(megapixelsWidget?.value || 0).toFixed(2);
                    status.textContent = `原图：${originalWidth} × ${originalHeight} ｜ 目标：${mp} 百万像素\n输出：${target.width} × ${target.height}`;
                    status.style.whiteSpace = "pre-line";
                };

                const updatePreview = () => {
                    originalWidth = 0;
                    originalHeight = 0;
                    updateStatus();
                    const value = String(imageWidget.value || "").trim();
                    if (!value) {
                        previewImage.style.display = "none";
                        previewImage.removeAttribute("src");
                        placeholder.style.display = "inline";
                        placeholder.textContent = "请选择或上传图像";
                        return;
                    }

                    const location = parseImageLocation(value);
                    const query = new URLSearchParams({
                        filename: location.filename,
                        subfolder: location.subfolder,
                        type: location.type,
                    });
                    if (previewRevision) query.set("_", String(previewRevision));
                    placeholder.style.display = "inline";
                    placeholder.textContent = "正在读取预览…";
                    previewImage.style.display = "none";
                    previewImage.src = api.apiURL(`/view?${query.toString()}`);
                };

                previewImage.onload = () => {
                    originalWidth = previewImage.naturalWidth;
                    originalHeight = previewImage.naturalHeight;
                    placeholder.style.display = "none";
                    previewImage.style.display = "block";
                    updateStatus();
                    node.setDirtyCanvas(true, true);
                };
                previewImage.onerror = () => {
                    previewImage.style.display = "none";
                    placeholder.style.display = "inline";
                    placeholder.textContent = "预览加载失败，请确认图像文件存在";
                    status.textContent = "图像读取失败";
                };

                const uploadButton = node.addWidget(
                    "button",
                    "加载选择图像",
                    null,
                    async () => {
                        const picker = document.createElement("input");
                        picker.type = "file";
                        picker.accept = "image/*";
                        picker.onchange = async () => {
                            const file = picker.files?.[0];
                            if (!file) return;
                            const form = new FormData();
                            form.append("image", file);
                            form.append("type", "input");
                            form.append("overwrite", "true");
                            uploadButton.name = "正在上传…";
                            uploadButton.disabled = true;
                            node.setDirtyCanvas(true, true);
                            try {
                                const response = await api.fetchApi("/upload/image", {
                                    method: "POST",
                                    body: form,
                                });
                                if (!response.ok) {
                                    throw new Error(`上传接口返回 ${response.status}`);
                                }
                                const result = await response.json();
                                const name = result.name || file.name;
                                const value = result.subfolder ? `${result.subfolder}/${name}` : name;
                                if (Array.isArray(imageWidget.options?.values) &&
                                    !imageWidget.options.values.includes(value)) {
                                    imageWidget.options.values.push(value);
                                }
                                previewRevision = Date.now();
                                imageWidget.value = value;
                                imageWidget.callback?.(value);
                                updatePreview();
                                showMessage(`已加载：${value}`);
                            } catch (error) {
                                showMessage(`图像上传失败：${error.message || error}`, true);
                            } finally {
                                uploadButton.name = "加载选择图像";
                                uploadButton.disabled = false;
                                node.setDirtyCanvas(true, true);
                            }
                        };
                        picker.click();
                    },
                );

                const previewWidget = node.addDOMWidget(
                    "预览图",
                    "nk_aigc_pixel_scale_preview",
                    root,
                    {
                        serialize: false,
                        hideOnZoom: false,
                        getMinHeight: () => PREVIEW_HEIGHT,
                        getMaxHeight: () => PREVIEW_HEIGHT,
                    },
                );
                previewWidget.serialize = false;

                const orderedWidgets = [
                    imageWidget,
                    uploadButton,
                    previewWidget,
                    methodWidget,
                    megapixelsWidget,
                    stepsWidget,
                ].filter(Boolean);
                node.widgets = [
                    ...orderedWidgets,
                    ...node.widgets.filter((widget) => !orderedWidgets.includes(widget)),
                ];

                const originalImageCallback = imageWidget.callback;
                imageWidget.callback = function (value, ...args) {
                    originalImageCallback?.apply(this, [value, ...args]);
                    updatePreview();
                    node.setDirtyCanvas(true, true);
                };
                for (const widget of [megapixelsWidget, stepsWidget]) {
                    if (!widget) continue;
                    const originalCallback = widget.callback;
                    widget.callback = function (...args) {
                        originalCallback?.apply(this, args);
                        updateStatus();
                        node.setDirtyCanvas(true, true);
                    };
                }

                updatePreview();
                requestAnimationFrame(() => {
                    const computed = node.computeSize();
                    node.setSize([Math.max(380, node.size[0], computed[0]), computed[1]]);
                    node.setDirtyCanvas(true, true);
                });
            });
        };

        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            onConfigure?.apply(this, arguments);
            const imageWidget = widgetByName(this, "image");
            requestAnimationFrame(() => imageWidget?.callback?.(imageWidget.value));
        };
    },
});
