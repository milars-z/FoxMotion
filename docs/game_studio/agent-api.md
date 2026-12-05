# FoxMotion Game Studio Agent API v1

Windows 工作机通过已有 SSH 隧道访问 `http://127.0.0.1:17860/api/v1`。网页继续使用 `/api/game`。后端、CLI 和 stdio MCP 使用同一份动作、角色与后处理模型。默认服务属于单个受信任的工作室，持有 read 权限即可读取该实例的角色库和候选素材。

[全部 HTTP 方法和路径](agent-inventory.md) · [机器可读契约](agent-openapi.json) · [实测记录](phase6-acceptance.md)

按设计册生产时，工作区工具使用同一组项目、图库、批次和原片 API，根据单位名归档双向动画。[单位批量生产与外部审片契约](unit-production.md)

## 配置 Windows 客户端

在仓库根目录运行以下命令。需要离线分发 SDK 时，可用 `python -m pip wheel --no-deps . -w data/phase6/sdk-dist` 构建 wheel，再复制到已准备好依赖的工作机。运行 MCP 时安装 mcp extra。生产清单中的图像路径相对于清单文件。

```powershell
py -3.12 -m venv data/phase6/sdk-env
data/phase6/sdk-env/Scripts/python -m pip install -e '.[mcp]'
$env:FOXMOTION_URL = 'http://127.0.0.1:17860'
$env:FOXMOTION_TOKEN_FILE = (Resolve-Path '.private/phase6/agent.token').Path
data/phase6/sdk-env/Scripts/foxmotion queue
data/phase6/sdk-env/Scripts/foxmotion catalog
```

隧道使用当前 Pod 的 SSH 直连端口。SSH 会话需保持连接。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\connect_runpod.ps1 -PodAddress (Read-Host 'Pod 直连地址') -SshPort (Read-Host 'SSH 端口')
```

## 首次生产与断线恢复

```powershell
data/phase6/sdk-env/Scripts/foxmotion submit examples/phase6/fox-four.yaml --key fox-art-v001
data/phase6/sdk-env/Scripts/foxmotion batch <batch_id>
data/phase6/sdk-env/Scripts/foxmotion task <job_id>
data/phase6/sdk-env/Scripts/foxmotion quality <asset_id>
data/phase6/sdk-env/Scripts/foxmotion download <asset_id> preview.gif walk.gif
data/phase6/sdk-env/Scripts/foxmotion download <asset_id> frames/frame_000.png frame.png
data/phase6/sdk-env/Scripts/foxmotion export <batch_id> godot-candidates.zip
```

使用 `units.json` 前，运行 `python examples/phase6/prepare_units.py` 从本机 assert/unit_f 准备 F02 与 F11 的等比例参考画布。

把 `submit` 换成 `run` 并加上 `--output godot-candidates.zip --wait 2400` 即可等待导出。CLI 也接受 JSON，例如 [两个角色、四个动作](../../examples/phase6/units.json)。同一次生产始终使用相同的 `--key`。项目、角色、图片上传与批次分别保存请求指纹和回执。相同键和内容会重放原 ID，修改内容后复用键返回 409。重复提交已完成的清单会读取现有结果。有意重新生成时使用新的生产键。

提交返回 HTTP 202，包含 `batch_id` 以及有序的 `tasks[{job_id, asset_id}]`。响应前会验证工作流能力、保存输入并提交 SQLite 事务。GPU 推理与 CPU 后处理在后台运行。`status` 是源视频状态，`asset_status` 是该版本的导出状态。获取 GIF 与图集之前等待资产 completed。超时后先用原键恢复回执，已有 ID 时直接查询。SDK 默认连接超时 8 秒、读写超时 90 秒、轮询 2 秒，可通过构造参数或 CLI 全局选项调整。不可变资产 ZIP 和原视频支持 HTTP Range 与 ETag。传输中断后，在同一次下载的重试中从已核验的范围边界继续，整份文件读取成功后才替换目标文件。

```python
from pathlib import Path
from foxmotion_sdk.client import Client
from foxmotion_sdk.manifest import submit_manifest
from foxmotion_sdk.models import BatchControl, Feedback, Finding, Recipe

with Client(poll_interval=3, timeout=120, connect_timeout=10) as api:
    ticket = submit_manifest(api, Path("examples/phase6/fox-four.yaml"), "fox-art-v001")
    state = api.wait(ticket.batch_id, timeout=2400)
    if state["status"] == "completed":
        item = ticket.tasks[1]
        api.download(item.asset_id, "contact.jpg", Path("review/contact.jpg"))
        api.original(item.job_id, Path("review/walk.mp4"))
        findings = Feedback(findings=[Finding(check="gait", result="uncertain",
            remedy="human_review", detail="逐帧核对左右脚交替承重。")])
        api.feedback(item.asset_id, findings, "fox-art-v001/walk-review")
        source = api.quality_report(item.asset_id)
        repair = source.recipe.model_copy(update={"align":"feet", "count":12})
        new_version = api.process(item.job_id, repair, "fox-art-v001/walk-repair")
        versions = api.versions(item.job_id)
```

`POST /tasks/{job_id}/process` 创建独立 CPU 版本。请求 Recipe 支持色键、边缘限制、去色溢、可选本地 U2NETP，以及先分割再去底色的 u2netp_color、时间裁切、抽样 FPS/时间点、帧顺序、帧时长、锚点、每帧偏移、对齐、图集布局、Godot 事件。重复回放同一处理键可取回同一版本。待新版完成后导出批次会取各动作最新完成版。单版本 ZIP 与 `asset_id` 永久对应。

## HTTP 调用

```http
POST /api/v1/batches HTTP/1.1
Authorization: Bearer <agent-token>
Content-Type: application/json
Idempotency-Key: fox-art-v001/batch

{"tier":"draft","gpu_hours":0.15,"max_tasks":1,"max_retries":0,"tasks":[{"character_id":"<替换为角色 UUID>","description":"原地行走，左右足交替","recipe":{"animation_name":"walk","count":16,"loop":true}}]}
```

角色库初始化顺序为 POST projects → POST projects/{id}/characters → POST characters/{id}/references。每次写入使用独立 Idempotency-Key。上传采用 multipart，字段 `file` 是原图，`payload` 是 JSON 字符串，例如 `{"purpose":"main","label":"正面","position":0}`。图库原图可通过 GET references/{ref_id} 获取。预检 POST preview 可检查解析后的提示词、槽位和参数。模型/LoRA/工作流是否可用以本机 capabilities 返回为准。

常见响应码：401 凭据缺失或撤销，403 权限不足，404 资源未找到，409 同键不同请求、状态冲突或预算限制，410 已登记的结果文件缺失，422 参数或能力校验失败，503 后端暂时不可用。支持的媒体成员包括 `preview.gif`、`preview.webp`、`seam.png`、`contact.jpg`、`sprite_sheet.png`、`frames/frame_000.png` 起的 PNG、`animation.json`、`sprite_frames.tres`、`animation.tscn`、`events.gd` 和 `asset.zip`。源视频单独通过 GET tasks/{id}/result 读取。

## 调度和成本

| 档位 | 自动选择 |
|---|---|
| Draft | 通常用已验过的 Ref2VA Turbo，目标 608 宽、2 秒及最少合法步数。显式首尾帧使用 image 工作流。带阶段的长动作选择更长时长及较大分辨率。|
| Production | 单主图的循环动作优先首尾帧约束，持有多视图或道具参照时采用参考工作流。优先较大分辨率和较长时长。|
| Custom | 使用角色配置和逐动作参数，通过现有能力检查。|

角色 profile、逐动作工作流、分辨率、时长、步数和选定引用均可显式指定。每次提交最多 32 项，清单可进一步限制 max_tasks。未显式指定任务 retries 时沿用批次 max_retries；每项任务的 retries 控制自动重试，批次 max_retries 限制自动与显式重试次数。相同优先级下优先已经加载的模式、模型与 LoRA；一张卡同时只执行一个推理。CPU 导出沿用单独的串行处理队列。

`PATCH batches/{id}` 接受 `{"paused":true}` 或 `{"paused":false,"gpu_hours":0.5}`；暂停后当前推理可完成。预算按批次全部真实推理尝试的 Worker 占用秒数累计，Mock 不消耗 GPU 小时。预算耗尽后阻止新的领取，并向当前 Comfy 任务发定向取消；底层执行器确认停止前可能超出预算。costs 使用网页生产设置中的每小时单价，单价为零表示未配置现金估算。engine_seconds 来自 ComfyUI 自身的开始和结束事件，缺少观测值时返回 null。它包含模型加载及节点执行；秒数和云商整台 Pod 的账单口径不同。

普通 Worker 重启保留队列、已完成项、版本、反馈及回执。运行中的真实任务通过已登记的 Comfy prompt_id 查找队列或历史并接管，失联的执行标记 interrupted。已完成源视频的 CPU 导出可重新领取。整盘重置时从最近快照恢复，需要重新签发本机凭据。恢复过程暂停未完 Agent 批次，先核对持久卷成片及原执行记录，再决定恢复或重试。快照之后、从未被备份的提交无法仅靠早期快照恢复。

在全新 Pod 上按照[历史部署与恢复说明](deployment.md)恢复运行时，然后从持久卷的 `/workspace/project/game-studio/foxmotion-game-<版本>.tar.gz` 校验并应用配套源码差异和已构建前端。数据目录尚不存在且服务已停止时运行 `bash deploy/runpod/restore.sh <快照 ID>`，随后在新本机凭据库签发需要的权限。

## 质量和人工验收

`GET assets/{id}/quality` 返回资产状态、配方、原画 ID、帧数与质量指标。检查循环边界差、相邻差异、重复帧、空帧、全不透明帧、残色和尺寸抖动，结合 contact.jpg、逐帧 PNG、GIF 和原视频判断。角色脸型、武器结构、动作含义和左右脚顺序需要视觉复核。反馈的 check、result、remedy、frames、detail 和 suggestion 由 Pydantic 验证。帧序号从零开始。修色边、调整锚点或抽样可选 postprocess；丢失肢体或武器、动作错误可选 regenerate；遮挡严重时可标记 uncertain/human_review。

CLI 的 `screen <asset_id>` 和 MCP 工具 `screen_quality` 会为上述十项生成初检意见，对需要看图的项目返回 uncertain。Agent 可补充视觉观察后再提交反馈。

Agent 的反馈与正式验收分开保存。批次包在 batch.json 内标记 candidate，保留各角色和动作的独立 Godot 场景、SpriteFrames、图集及 PNG。正式角色包 GET characters/{id}/export 只收录工作台人工接受的版本。批次包自带 project.godot；也可以把单个动画目录整体放入现有 Godot 4 项目的 res:// 下。

## MCP 与访问控制

安装 `.[mcp]` 后把 [stdio 配置示例](../../examples/phase6/codex-config.toml) 合并到客户端配置。资产输入输出范围由 FOXMOTION_ASSET_ROOT 指定；可选择工作室批准的目录。客户端通过 list_tools 发现工具，submit_batch 返回回执，batch_status/task_status 查询，preview 返回图片，postprocess 和 export_batch 操作独立版本。协议使用 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 和[本机 stdio 传输](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)。

在 Pod 上由操作员设置实际 DATA_DIR 后签发。凭据只显示一次，将输出重定向到权限 0600 的文件。Windows 端用仅当前用户和 SYSTEM 可读的 ACL。令牌库位于 DATA_DIR 同级的 `<目录名>-agent-auth/tokens.sqlite3`，只保存不可逆摘要，独立于素材快照。撤销立即生效。

```sh
umask 077
export DATA_DIR=/opt/video-runtime/data
cd /opt/projects/FoxMotion
/opt/video-runtime/studio/bin/python -m backend.agent.tokens issue artist-agent --scopes read library generate process feedback > ~/artist-agent.token
/opt/video-runtime/studio/bin/python -m backend.agent.tokens list
/opt/video-runtime/studio/bin/python -m backend.agent.tokens revoke artist-agent
```

权限可单独授予 read、library、generate、process、feedback。网页真实 GPU 提交和正式验收使用独立 operator 凭据，浏览器认证用户名为 studio。MCP 仅配置 Agent 凭据。远程网关只转发 `/api/v1/`，在网关认证、限流、终止 HTTPS，向上游传递 Bearer 并将上游 Host 固定为 127.0.0.1。API 和 ComfyUI 继续监听回环。当前交付使用 SSH 隧道，未部署公网网关。不要把示例中的占位符换成真实密钥后提交版本库。

横版短腿角色的批量清单支持 `sideview` 动作约束、角色专属器械和出手参考图。[横版动画生产流程](sideview-production.md)
