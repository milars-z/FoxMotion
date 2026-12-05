# Phase 6 自动化验收与性能报告

2026-12-05，在 Windows 工作站与已授权的单卡 NVIDIA A40 Pod 上运行。实际付费队列只新增了 4 条 Draft 视频任务。四次推理全部成功，自动重试 0 次，候选版本均未获得人工正式验收。

## 从素材到结果

本地从 `assert/unit_f/F02.png` 与 `F11.png` 读取两张 2048 × 2048 原画，等比例缩小后加白边送入 608 × 352 参考画布。F02 为锤盾卫士，F11 为腰挂战鼓的双棒鼓手。每个角色分别生成原地行走、单次攻击，两个动作各使用固定种子以便复查。帧提取、分割、脚底对齐和打包均在 CPU 上完成。既有狐法师走路视频用于验证历史资产的重处理与反馈。

| 交付动作 | 最终版本 | 视觉复核 |
|---|---|---|
| F02 行走 | f758a3df-82ef-4d06-a868-ad85708dbc1e | 装甲、盾牌和持锤清晰，步幅较小。盾牌遮挡小腿，左右承重仍需逐帧核对。 |
| F02 攻击 | 7cd783cb-9121-40f7-b024-4635f2ef78b9 | 举锤、下挥、收招可辨。第 3–5 帧锤柄与前臂合并，正式攻击建议重新生成挥击段。 |
| F11 行走 | e646d52a-f321-469c-9126-3c766deb46ae | 面具、头发和腰鼓清晰。脚下仍有少量投影，上身摆动比脚步更明显。 |
| F11 攻击 | 89b76e52-fb36-4cd8-b91b-d2dc28d656c7 | 可见交替击鼓和恢复。第 4、7、10 帧手、棒与鼓沿互相遮挡，棒形需改进。 |

每条最终动画为 16 张 256 × 256 RGBA PNG，Godot 时间轴为 8 FPS、2.00 秒；单条 GIF 的编码延时量化为每帧 120 毫秒，实测播放 1.92 秒。另附 1024 × 1024 图集、带帧号的联系图、Godot 场景和 SpriteFrames。四条序列均有透明与不透明像素，未检测到全空帧或完全重复的相邻帧。工程级验收保留上述美术问题。[预览与本地素材目录](../../data/phase6/exports/) · [结构化视觉反馈](../../data/phase6/exports/visual-review.json)

## A40 实测

批次 `83061c3f-b72b-47ea-a6b1-b055b145ded5`。Ref2VA Turbo，608 × 352，2 秒，4 steps。API 返回回执时尚未完成推理。首次建立项目、上传两张图并提交整批共 11.38 秒。以下耗时来自服务端；网络传输不计入 GPU 尝试时间。

| 动作 | Worker 占用秒 | Comfy 执行秒 | 首版 CPU 导出秒 | 采样峰值显存 MiB | 容器内存 MiB |
|---|---:|---:|---:|---:|---:|
| F02 行走，首次加载 | 535.689 | 533.521 | 0.881 | 40,715 | 47,667 |
| F02 攻击 | 35.502 | 33.001 | 0.760 | 40,491 | 47,219 |
| F11 行走 | 34.965 | 32.967 | 0.683 | 40,747 | 47,226 |
| F11 攻击 | 35.275 | 33.001 | 0.560 | 40,491 | 47,235 |

真实 Worker 占用合计 **641.43 秒（0.1782 GPU 小时）**，批次预算 1,620 秒（0.45 GPU 小时）。后三条平均占用 35.25 秒。Comfy 执行时间取自本机 history 中的 execution_start 与 execution_success 时间戳，含加载和工作流节点执行。显存为每 3 秒设备采样，内存取容器 cgroup。单价设置为零，无法由此推算实际云账单。没有失败的 GPU 尝试。

前三个初版的 CPU 导出与下一项 Worker 执行重叠。根据不可变 ZIP 写入时间与导出耗时反推，重叠分别约为 0.88、0.76、0.68 秒；这组数据覆盖 4 项短片。保持一张卡串行推理和一个 CPU 后处理队列。新版本另外记录 CPU 开始/结束时刻，便于持续测量。[机器可读性能记录](../../data/phase6/exports/performance.json)

初始白色色键留下阴影。试验三档色键容差后，强色键会损伤 F11 白面具，单用 U2NETP 又会保留头旁矩形底色。最终 F02 使用原分辨率分割，F11 使用分割叠加温和色键，分别在序列统一画布上裁切。F11 两条混合抠图的 CPU 耗时约 6 秒。所有这些尝试只复用了原视频。

## 自动化验证

| 验证 | 结果 |
|---|---|
| Python 回归 | 101 项通过。覆盖原视频工作台、Game Studio、并发同键、键冲突、凭据撤销、匿名 GPU 拒绝、预算中止、暂停/恢复、重试上限、快照恢复与接管。 |
| 网页回归 | 7 项前端单元测试、3 项 Playwright 场景通过，包含角色生成、编辑、下载和正式角色包。|
| Mock 端到端 | 从狐法师 YAML 建库和上传，一批生成 idle、walk、attack、cast，经状态轮询取逐帧与预览，提交 QA、创建 CPU 版本并导出 Godot 包。真实 stdio MCP 客户端完成握手、枚举工具并读取 PNG。Mock 的图像为校准视频。 |
| 真实重放 | 多次用相同清单键重发，包括 SSH 隧道重连后的调用。保持同一批次、4 个 job ID 和 4 次 GPU 尝试。 |
| 真实 API 与 QA | 读取参考图、原视频、GIF、逐帧 PNG 和联系图；校验 HTTP 返回的 PNG 与版本 ZIP 中对应帧逐字节一致；4 个最终版本各写入 10 项结构化反馈。 |
| Godot | Godot 4.6.1 headless 导入/播放四个最终动画。逐帧对照图集像素、时长、事件与透明通道。Godot 导入器无法解码动画 WebP；已将其保留在预览 API 和单版本 ZIP，批次包不再收录该文件。整批导出含 project.godot、4 个动画场景和 64 张 PNG。 |
| 失败恢复 | 首次对狐法师旧版本尝试改为 12 帧时，其 36 项手工帧时长与新帧数冲突，产生一个失败的 CPU 版本。已保留手工时间轴并成功重处理，同类无效请求现在会在提交前校验。 |

Godot 批次包为 12,672,151 字节，SHA-256 为 `b4cbdada22ecdf7729ee3fec1c7c779c416bf6ca142e48239d74be6d6cb709d4`。工作站复用已校验的单版本下载，按服务器实际导出的 ZIP 成员重新组装，整包摘要与 Pod 一致。[Godot 批次包](../../data/phase6/exports/godot-candidates.zip) · [导出回执](../../data/phase6/exports/export-receipt.json)

持久卷快照 `20261205T083822Z-5d2cd99cabb0458bb728b218976d9194` 已在同一 Pod 的隔离目录恢复。18 条视频任务、24 个资产版本、4 个角色、7 张引用图、20 个幂等回执、6 条反馈均核对成功，已完成资产 ZIP 的 SHA-256 全部一致，缺失成片 0 项；凭据库单独存放。没有重置在线 Pod 做破坏性测试。

Mock 实际清单提交和四动作、CPU 修订、MCP、导出的原始日志可在 [Mock 运行报告](../../data/phase6/mock-release/report.json) 中查看。[真实无网页流程报告](../../data/phase6/real/report.json) 记录真实素材、狐法师时间轴修复和第一次整包导出；最终 Godot 兼容性修订与整包摘要见上文。

## 复现

```powershell
.venv/Scripts/python scripts/agent_mock.py examples/phase6/fox-four.yaml data/phase6/mock-check --sdk-python data/phase6/sdk-env/Scripts/python.exe
.venv/Scripts/python examples/phase6/prepare_units.py
$env:FOXMOTION_URL = 'http://127.0.0.1:17860'
$env:FOXMOTION_TOKEN_FILE = (Resolve-Path '.private/phase6/agent.token').Path
data/phase6/sdk-env/Scripts/python scripts/agent_acceptance.py examples/phase6/units.json data/phase6/real --key phase6-units-f02-f11-run01 --existing 87d54391-846e-4330-9b2c-79032dd87462
```

使用本次运行的既有键会恢复同一批次。替换键会提交新的付费生产批次。[API、SDK、CLI 与 MCP 接入说明](agent-api.md)
