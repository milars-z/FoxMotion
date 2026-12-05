# 游戏动画生产调研

2026-12-05 核对了上游模型卡、引擎文档和本仓的工作流绑定。

| 问题 | 对实现的影响 | 一手资料 |
|---|---|---|
| 素材生产流程 | 帧灵公开演示从角色参考图生成动作、选帧、去底和导出。按这几个操作设计独立工作区，生成后保留原片供重复处理。 | [帧灵素材工作台](https://cn.framesprite.com/character) |
| 模型输入 | FL2VA 接受零至两张关键帧。Ref2VA 上游最多九张图，混合素材总数上限十二。本仓还要检查当前部署的 manifest、节点与可用组合。角色与装备分开标注，按实际上传顺序绑定 `<Picture 1>` 等引用。 | [H3 模型卡及社区许可证](https://huggingface.co/MiniMaxAI/MiniMax-H3)、[ComfyUI 原生工作流](https://docs.comfy.org/tutorials/video/minimax/minimax-h3) |
| 像素动画专用权重 | Wan2-2-pixel-animate 提供 Wan 2.2 I2V 适配器和 Comfy 工作流，模型卡标注 Apache-2.0 并要求参考底模条款。需要独立 Wan 路由和像素画测试。Tessera-Anim Small 提供固定尺寸、多方向动作，模型卡标明 CC BY-NC 4.0，商业游戏不能据此直接采用。 | [Wan 像素动画适配器](https://huggingface.co/styly-agents/Wan2-2-pixel-animate)、[Tessera-Anim](https://huggingface.co/thejagstudio/tessera-anim-small) |
| 去底与循环 | 纯色背景可以用与边界连通的色差遮罩保护角色内部同色区域。对复杂背景，SAM 2 可把首帧提示传播到后续帧，需评测细武器和半透明粒子。相同首尾姿势只约束接缝，仍要查看脚步相位与装备轮廓。 | [SAM 2 源码、模型及许可证](https://github.com/facebookresearch/sam2) |
| 帧动画与骨骼 | 骨骼可复用动作并精确控制关节，需要分层绑定。逐帧图像可容纳服装变形和粒子，检查点是逐帧外观和游戏内基线。Godot SpriteFrames 的单帧时长以播放速率的倍数表示。 | [Godot 骨骼](https://docs.godotengine.org/en/stable/tutorials/animation/2d_skeletons.html)、[SpriteFrames](https://docs.godotengine.org/en/stable/classes/class_spriteframes.html) |
| 推理加速 | SageAttention 和 FlashAttention 更换注意力实现，TeaCache 复用扩散中间结果。各自需要与实际 GPU、Torch、精度、H3 工作流联合测量。保留历史运行时作为对照组。 | [SageAttention](https://github.com/thu-ml/SageAttention)、[FlashAttention](https://github.com/Dao-AILab/flash-attention)、[TeaCache](https://github.com/ali-vilab/TeaCache) |

上游 H3 核心权重采用 MiniMax H3 Community License。INT8 转换、Turbo 和选配 LoRA 的文件版本分别以部署清单为准。上游示例分辨率与本机实际暴露的可选分辨率分开记录。单次姿势正确率和游戏项目的商业授权均需针对最终所选素材和权重复核。

U²-Net 源码许可为 Apache-2.0。已核对用于诊断的 Extreme Realism 版本 3446189 模型卡，其许可字段为 `other`，未看到该页给出明确的游戏商用授权。此适配器仅用于指定的加载切换试验，狐法师和原创法师素材均走原有 H3 工作流。两张狐法师原画和帧灵成品由用户提供，样片留在本机工作目录与用户指定的私有 Pod。原画和成品没有加入 Git 发布包。[H3 许可正文](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) · [U²-Net 许可](https://github.com/xuebinqin/U-2-Net/blob/master/LICENSE) · [适配器版本模型卡](https://huggingface.co/Sentinel7/h3/blob/main/2834417/3446189/README.md)
