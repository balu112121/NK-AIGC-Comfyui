const { app } = window.comfyAPI.app;

const MAX_IMAGES = 10;
const PLACEHOLDER =
  "南光AIGC丨AI绘画提示词、模型、图像、音频、视频、工作流定制，节点软件开发服务。";

app.registerExtension({
  name: "NK.AIGC.WanImageDynamic",

  async beforeRegisterNodeDef(nodeType, nodeData, app) {
    if (nodeData.name !== "NKWanImageNode") return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;

    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated
        ? onNodeCreated.apply(this, arguments)
        : undefined;

      const promptWidget = this.widgets?.find((w) => w.name === "prompt");
      if (promptWidget) {
        const el =
          promptWidget.inputEl ||
          promptWidget.element ||
          promptWidget.textarea;
        if (el) {
          el.placeholder = PLACEHOLDER;
          el.style.setProperty("--comfy-input-placeholder-color", "#888");
        }
      }

      const node = this;

      if (
        !node.inputs ||
        node.inputs.filter((i) => i.name?.startsWith("image_")).length === 0
      ) {
        node.addInput("image_1", "IMAGE");
      }

      function connectedImageCount() {
        return node.inputs
          .filter((i) => i.name?.startsWith("image_"))
          .filter((i) => i.link != null).length;
      }

      function ensureNextSlot() {
        const imageInputs = node.inputs.filter((i) =>
          i.name?.startsWith("image_")
        );
        const connected = connectedImageCount();
        const currentSlots = imageInputs.length;
        if (connected >= currentSlots && currentSlots < MAX_IMAGES) {
          node.addInput(`image_${currentSlots + 1}`, "IMAGE");
        }
      }

      const origOnConnectionsChange = node.onConnectionsChange;
      node.onConnectionsChange = function (
        type,
        index,
        connected,
        link_info,
        slot
      ) {
        if (origOnConnectionsChange) {
          origOnConnectionsChange.apply(this, arguments);
        }
        if (type === "input") {
          ensureNextSlot();
        }
      };

      return r;
    };
  },
});