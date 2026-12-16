// web/js/nk_aigc_ben3_remove_bg.js
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
    name: "NK.AIGC.BEN3RemoveBackground",

    async nodeCreated(node) {
        if (node.comfyClass !== "NK_AIGC_BEN3RemoveBackground") return;

        // ── 构建 DOM 容器 ──────────────────────────────
        const container = document.createElement("div");
        container.style.cssText =
            "width:100%; padding:6px; box-sizing:border-box; background:#1e1e1e; border-radius:4px;";

        // 文件选择按钮
        const fileInput = document.createElement("input");
        fileInput.type = "file";
        fileInput.accept = "image/*";
        fileInput.style.cssText =
            "width:100%; margin-bottom:6px; color:#ccc; font-size:12px;";
        container.appendChild(fileInput);

        // 预览图
        const preview = document.createElement("img");
        preview.style.cssText =
            "width:100%; max-height:220px; object-fit:contain; display:none; " +
            "background:#111; border-radius:4px; border:1px solid #333;";
        container.appendChild(preview);

        // ── 注册为 DOM Widget ──────────────────────────
        const domWidget = node.addDOMWidget("image_upload_preview", "div", container, {
            getValue() {
                const w = node.widgets?.find((w) => w.name === "image");
                return w?.value || "";
            },
            setValue() {
                /* 由上传逻辑直接写回 image widget */
            },
        });

        // 让 widget 拥有合理的初始高度
        domWidget.computeSize = () => [320, 280];

        // ── 文件选择 → 上传 → 设置 widget → 刷新预览 ──
        fileInput.addEventListener("change", async (e) => {
            const file = e.target.files?.[0];
            if (!file) return;

            const formData = new FormData();
            formData.append("image", file);
            formData.append("type", "input");

            try {
                const resp = await api.fetchApi("/upload/image", {
                    method: "POST",
                    body: formData,
                });
                if (!resp.ok) {
                    throw new Error(`上传失败 HTTP ${resp.status}`);
                }
                const data = await resp.json();
                const filename = data.name;

                // 写入后端节点的 image widget
                const imageWidget = node.widgets?.find((w) => w.name === "image");
                if (imageWidget) {
                    imageWidget.value = filename;
                }

                // 显示预览（使用 /view 接口读取 input 目录中的图像）
                preview.src =
                    `/view?filename=${encodeURIComponent(filename)}` +
                    `&type=input&subfolder=${encodeURIComponent(data.subfolder || "")}`;
                preview.style.display = "block";

                // 自适应节点高度，避免预览被裁切
                const newHeight = Math.max(node.size[1], 340);
                node.setSize([Math.max(node.size[0], 340), newHeight]);
                app.graph.setDirtyCanvas(true, true);
            } catch (err) {
                console.error("[NK-AIGC] 图像上传失败:", err);
                alert("图像上传失败：" + err.message);
            }
        });

        // ── 如果节点已有 image 值（重新打开工作流），恢复预览 ──
        const imageWidget = node.widgets?.find((w) => w.name === "image");
        if (imageWidget?.value) {
            preview.src =
                `/view?filename=${encodeURIComponent(imageWidget.value)}&type=input`;
            preview.style.display = "block";
        }
    },
});