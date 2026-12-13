// web/js/qwen_image_node.js
import { app } from "../../../scripts/app.js";

const NODE_NAME = "NKQwenImage";
const PREFIX = "image_";
const MAX_IMAGES = 10;
const PLACEHOLDER_TEXT = "南光AIGC丨AI绘画提示词、模型、图像、音频、视频、工作流定制，节点软件开发服务。";

// ✅ 强制注入 CSS，确保占位符为 30% 灰度，且聚焦时消失
const style = document.createElement("style");
style.innerHTML = `
  textarea.nk-qwen-prompt::placeholder {
    color: rgba(255, 255, 255, 0.3) !important;
    opacity: 1 !important;
    transition: color 0.1s;
  }
  textarea.nk-qwen-prompt:focus::placeholder {
    color: transparent !important;
  }
`;
document.head.appendChild(style);

app.registerExtension({
  name: "NK-AIGC-QwenImage",

  async beforeRegisterNodeDef(nodeType, nodeData, app) {
    if (nodeData.name !== NODE_NAME) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;

    nodeType.prototype.onNodeCreated = function () {
      onNodeCreated?.apply(this, arguments);
      const node = this;

      // ── 处理提示词占位符 ──
      const promptWidget = node.widgets?.find((w) => w.name === "prompt");
      if (promptWidget) {
        // 1. 清除旧工作流里可能缓存的实际文字
        if (promptWidget.value === PLACEHOLDER_TEXT) {
          promptWidget.value = "";
        }

        // 2. 劫持绘制函数，确保 DOM 元素加载后应用样式
        const origDraw = promptWidget.draw;
        promptWidget.draw = function (ctx, node, widget_width, y, widget_height) {
          origDraw?.apply(this, arguments);
          
          let textarea = this.inputEl;
          if (!textarea && this.element) {
            textarea = this.element.tagName === "TEXTAREA" ? this.element : this.element.querySelector("textarea");
          }

          if (textarea && !textarea.hasAttribute("data-nk-initialized")) {
            textarea.setAttribute("data-nk-initialized", "true");
            textarea.classList.add("nk-qwen-prompt");
            textarea.placeholder = PLACEHOLDER_TEXT;
            
            if (textarea.value === PLACEHOLDER_TEXT) {
              textarea.value = "";
            }

            textarea.addEventListener("input", () => {
              promptWidget.value = textarea.value;
            });
          }
        };
      }

      // ── 动态图像输入折叠 ──
      const rebuildImageInputs = (visibleCount) => {
        if (node.inputs) {
          for (let i = node.inputs.length - 1; i >= 0; i--) {
            if (node.inputs[i].name?.startsWith(PREFIX)) {
              node.removeInput(i);
            }
          }
        }
        for (let i = 1; i <= visibleCount; i++) {
          node.addInput(`${PREFIX}${i}`, "IMAGE");
        }
      };

      // 初始只显示 image_1
      rebuildImageInputs(1);

      // 监听连接事件，动态增加输入槽
      const origOnConnectionsChange = node.onConnectionsChange;
      node.onConnectionsChange = function (type, index, connected, link_info) {
        origOnConnectionsChange?.apply(this, arguments);

        if (type !== LiteGraph.INPUT) return;

        const inputName = node.inputs?.[index]?.name;
        if (!inputName?.startsWith(PREFIX)) return;

        const currentNum = parseInt(inputName.replace(PREFIX, ""), 10);
        if (isNaN(currentNum)) return;

        if (connected) {
          const maxConnected = Math.max(
            ...node.inputs
              .filter((inp) => inp.name?.startsWith(PREFIX))
              .map((inp) => parseInt(inp.name.replace(PREFIX, ""), 10))
              .filter((n) => !isNaN(n)),
            0
          );

          if (currentNum === maxConnected && maxConnected < MAX_IMAGES) {
            node.addInput(`${PREFIX}${maxConnected + 1}`, "IMAGE");
          }
        }
      };
    };
  },
});