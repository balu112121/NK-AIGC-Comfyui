// NK-AIGC-Comfyui/web/js/qwen_image_2_1_text_encode.js

import { app } from "../../scripts/app.js";

const NODE_TYPE    = "NK_AIGC_QwenImage21TextEncode";
const MAX_IMAGES   = 10;
const IMAGE_PREFIX = "image_";

const PRESET_SIZES = {
    "1:1 (Square)":               [1024, 1024],
    "2:3 (Portrait Photo)":       [832,  1248],
    "3:2 (Photo)":                [1248, 832],
    "3:4 (Portrait Standard)":    [864,  1152],
    "4:3 (Standard)":             [1152, 864],
    "16:9 (Widescreen)":          [1280, 720],
    "9:16 (Portrait Widescreen)": [720,  1280],
    "21:9 (Ultrawide)":           [1680, 720],
};

app.registerExtension({
    name: "NK.AIGC.QwenImage21TextEncode",

    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;

        // ── 节点创建：延迟等待 inputs 同步，然后折叠 image_2~image_10 ──
        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const r = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;
            setTimeout(() => this._nkInitInputs(), 120);
            return r;
        };

        // ── 加载已保存工作流：按已连接状态恢复可见插槽 ──
        const onConfigure = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function () {
            const r = onConfigure ? onConfigure.apply(this, arguments) : undefined;
            setTimeout(() => this._nkInitInputs(), 120);
            return r;
        };

        // ── 初始化/恢复可见插槽 ──
        nodeType.prototype._nkInitInputs = function () {
            if (!this.inputs) return;

            let connectedCount = 0;
            let maxConnected = 0;
            for (const inp of this.inputs) {
                if (!inp.name?.startsWith(IMAGE_PREFIX)) continue;
                const idx = parseInt(inp.name.slice(IMAGE_PREFIX.length), 10);
                if (Number.isNaN(idx)) continue;
                if (inp.link != null) {
                    connectedCount++;
                    maxConnected = Math.max(maxConnected, idx);
                }
            }

            let visible;
            if (maxConnected >= MAX_IMAGES) {
                visible = MAX_IMAGES;
            } else {
                visible = Math.min(Math.max(connectedCount + 1, 1), MAX_IMAGES);
            }

            this._nkImageCount = visible;
            this._nkSyncImageInputs();
            this._nkBindWidgets();
        };

        // ── 连接变化：动态折叠/展开 image_N ──
        const onConnectionsChange = nodeType.prototype.onConnectionsChange;
        nodeType.prototype.onConnectionsChange = function (type, index, connected, linkInfo) {
            const r = onConnectionsChange
                ? onConnectionsChange.apply(this, arguments)
                : undefined;

            if (!this.inputs) return r;

            let connectedCount = 0;
            let maxConnected = 0;
            for (const inp of this.inputs) {
                if (!inp.name?.startsWith(IMAGE_PREFIX)) continue;
                const idx = parseInt(inp.name.slice(IMAGE_PREFIX.length), 10);
                if (Number.isNaN(idx)) continue;
                if (inp.link != null) {
                    connectedCount++;
                    maxConnected = Math.max(maxConnected, idx);
                }
            }

            let visible;
            if (maxConnected >= MAX_IMAGES) {
                visible = MAX_IMAGES;
            } else {
                visible = Math.min(Math.max(connectedCount + 1, 1), MAX_IMAGES);
            }

            if (visible !== this._nkImageCount) {
                this._nkImageCount = visible;
                this._nkSyncImageInputs();
            }

            return r;
        };

        // ── 折叠/展开 image_1 ~ image_10 ──
        nodeType.prototype._nkSyncImageInputs = function () {
            if (!this.inputs) return;
            const visible = this._nkImageCount || 1;
            let changed = false;

            for (let i = 1; i <= MAX_IMAGES; i++) {
                const inp = this.inputs.find(
                    (x) => x.name === `${IMAGE_PREFIX}${i}`
                );
                if (!inp) continue;

                const shouldHide = i > visible;
                if (inp.hidden !== shouldHide) {
                    inp.hidden = shouldHide;
                    changed = true;
                }
            }

            if (changed) {
                this.setSize(this.computeSize());
                app.graph.setDirtyCanvas(true, true);
            }
        };

        // ── 模式 / 图像尺寸 / Latent宽高 联动 ──
        nodeType.prototype._nkBindWidgets = function () {
            const modeWidget   = this.widgets?.find((w) => w.name === "mode");
            const sizeWidget   = this.widgets?.find((w) => w.name === "image_size");
            const widthWidget  = this.widgets?.find((w) => w.name === "latent_width");
            const heightWidget = this.widgets?.find((w) => w.name === "latent_height");

            if (!modeWidget || !sizeWidget || !widthWidget || !heightWidget) return;
            if (modeWidget._nkBound) return;
            modeWidget._nkBound = true;

            const applyPreset = () => {
                if (modeWidget.value === "预设比例") {
                    const preset = PRESET_SIZES[sizeWidget.value] || [1024, 1024];
                    widthWidget.value  = preset[0];
                    heightWidget.value = preset[1];
                    widthWidget.disabled  = true;
                    heightWidget.disabled = true;
                    sizeWidget.disabled   = false;
                } else {
                    widthWidget.disabled  = false;
                    heightWidget.disabled = false;
                    sizeWidget.disabled   = true;
                }
                app.graph.setDirtyCanvas(true, true);
            };

            const originMode = modeWidget.callback;
            modeWidget.callback = function (v) {
                if (originMode) originMode.apply(this, arguments);
                applyPreset();
            };

            const originSize = sizeWidget.callback;
            sizeWidget.callback = function (v) {
                if (originSize) originSize.apply(this, arguments);
                if (modeWidget.value === "预设比例") applyPreset();
            };

            applyPreset();
        };
    },
});