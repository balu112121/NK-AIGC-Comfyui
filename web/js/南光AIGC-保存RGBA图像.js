// NK-AIGC-Comfyui/web/js/南光AIGC-保存RGBA图像.js

import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
  name: "NK-AIGC.SaveRGBAImage",

  async beforeRegisterNodeDef(nodeType, nodeData, app) {
    if (nodeData.name !== "NK_AIGC_SaveRGBAImage") {
      return;
    }

    const onNodeCreated = nodeType.prototype.onNodeCreated;

    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated
        ? onNodeCreated.apply(this, arguments)
        : undefined;

      // 只读提示：输出目录
      const dirWidget = this.addWidget(
        "text",
        "输出目录",
        "ComfyUI/output（PNG 保留 Alpha）",
        () => {},
        { serialize: false }
      );
      if (dirWidget.inputEl) {
        dirWidget.inputEl.readOnly = true;
        dirWidget.inputEl.style.opacity = "0.75";
        dirWidget.inputEl.style.cursor = "default";
      }

      // 只读状态：显示最后保存的文件名
      const statusWidget = this.addWidget(
        "text",
        "最后保存",
        "—",
        () => {},
        { serialize: false }
      );
      if (statusWidget.inputEl) {
        statusWidget.inputEl.readOnly = true;
        statusWidget.inputEl.style.opacity = "0.85";
        statusWidget.inputEl.style.cursor = "default";
      }

      this._nkRgbaStatusWidget = statusWidget;

      const onExecuted = (event) => {
        const detail = event && event.detail;
        if (!detail) return;
        if (String(detail.node) !== String(this.id)) return;

        const images = detail.output && detail.output.images;
        if (!images || !images.length) return;

        const item = images[0];
        const subfolder = item.subfolder ? `${item.subfolder}/` : "";
        const text = `${subfolder}${item.filename || "已保存"}`;

        statusWidget.value = text;
        if (statusWidget.inputEl) {
          statusWidget.inputEl.value = text;
        }
        this.setDirtyCanvas(true, true);
      };

      api.addEventListener("executed", onExecuted);

      const originalOnRemoved = this.onRemoved;
      this.onRemoved = function () {
        api.removeEventListener("executed", onExecuted);
        if (typeof originalOnRemoved === "function") {
          originalOnRemoved.apply(this, arguments);
        }
      };

      return result;
    };
  },
});