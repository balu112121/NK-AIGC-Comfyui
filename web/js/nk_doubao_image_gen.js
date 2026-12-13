import { app } from "../../scripts/app.js";

const NODE_CLASS = "NK_AIGC_DoubaoImageGenAPI";
const MAX_IMAGES = 10;

function updateSlots(node) {
  if (!node.inputs) return;

  // 初始化缓存（用于存放被折叠隐藏的槽位）
  if (!node._allInputs) {
    node._allInputs = {};
  }

  // 将当前显示的 inputs 收集到缓存中
  node.inputs.forEach(inp => {
    if (/^图像\d+$/.test(inp.name)) {
      node._allInputs[inp.name] = inp;
    }
  });

  // 确保 1~10 个槽位对象都在缓存中
  for (let i = 1; i <= MAX_IMAGES; i++) {
    const name = `图像${i}`;
    if (!node._allInputs[name]) {
      node._allInputs[name] = { name, type: "IMAGE", link: null };
    }
  }

  // 统计当前的连线情况
  let connectedCount = 0;
  let maxConnectedIdx = -1;
  let imageInputs = [];
  
  for (let i = 1; i <= MAX_IMAGES; i++) {
    const name = `图像${i}`;
    const inp = node._allInputs[name];
    imageInputs.push(inp);
    if (inp.link != null) {
      connectedCount++;
      maxConnectedIdx = i - 1;
    }
  }

  // 核心规则：已连接 N 张 -> 显示 N+1 个槽；跳连则保证显示到最大槽位+1
  const visibleCount = Math.min(MAX_IMAGES, Math.max(connectedCount + 1, maxConnectedIdx + 2));
  
  // 截取需要显示的图像槽位
  const visibleImages = imageInputs.slice(0, visibleCount);
  
  // 保留其他非图像输入
  const nonImages = node.inputs.filter(inp => !/^图像\d+$/.test(inp.name));

  // 重组输入数组
  const newInputs = [...visibleImages, ...nonImages];
  
  // 检查数组是否发生改变
  let changed = false;
  if (node.inputs.length !== newInputs.length) {
    changed = true;
  } else {
    for (let i = 0; i < node.inputs.length; i++) {
      if (node.inputs[i] !== newInputs[i]) {
        changed = true;
        break;
      }
    }
  }

  if (changed) {
    node.inputs.length = 0;
    newInputs.forEach(inp => node.inputs.push(inp));

    // 修复 slot_index 防止连线错位
    node.inputs.forEach((inp, idx) => {
      inp.slot_index = idx;
    });

    // 重新计算节点高度
    const newHeight = node.computeSize()[1];
    if (Math.abs(node.size[1] - newHeight) > 1) {
      node.setSize([node.size[0], newHeight]);
    }
    app.graph.setDirtyCanvas(true, true);
  }
}

app.registerExtension({
  name: "NK.AIGC.DoubaoImageGen",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_CLASS) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      onNodeCreated?.apply(this, arguments);
      const node = this;
      
      // 节点刚生成时初始化隐藏
      setTimeout(() => updateSlots(node), 20);

      // 监听连线/断线变化
      const onConnectionsChange = node.onConnectionsChange;
      node.onConnectionsChange = function (type, index, connected, link_info) {
        onConnectionsChange?.apply(this, arguments);
        if (type === 1) { 
          updateSlots(node);
        }
      };
    };

    // 加载已有工作流时，恢复折叠状态
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      onConfigure?.apply(this, arguments);
      this._allInputs = null; // 清除旧缓存
      setTimeout(() => updateSlots(this), 20);
    };
  },
});