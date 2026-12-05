# Game Studio HTTP 接口审计

以下清单从 FastAPI 的实际 OpenAPI 路由生成。受信任工作台保留原路径，外部程序使用 v1。运行 `python scripts/agent_contract.py` 可重新生成清单和契约。

## 审计结果

| 已有实现 | 调用位置 | Phase 6 补足 |
|---|---|---|
| 项目、角色、多图参考、用途排序、提示词预检、批量提交 | frontend/src/game/Generator.tsx、GameStudio.tsx 与 backend/game/library.py | 复用原事务，增加可重放回执、独立批次号和参数档位 |
| GPU 串行、任务重试、同优先级复用模型、计费 | backend/worker.py、backend/game/production.py 与前端 Production.tsx | 每批暂停、预算中止、明细和可确认的重启接管 |
| 视频抽帧、透明通道、色键/分割、裁切、逐帧编辑、版本与 Godot | frontend/src/game/Editor.tsx、backend/game/queue.py、assets.py、godot.py | CPU 版本提交可重放、联系图、结构化反馈与整批候选包 |
| 人工接受与正式角色包 | backend/game/character_export.py | Agent 只读验收状态、写独立反馈，工作台正式审批使用操作员权限 |
| 状态轮询、媒体下载与原有验收脚本 | backend/api/app.py、scripts/game_acceptance.py | 原脚本使用文件回执；新增脚本验证服务端幂等、SDK、CLI、stdio MCP 和 Godot 包 |

语义质量（角色一致、武器形状、左右脚和动作含义）仍由可看图的 Agent 或人工复核。工作室 Token 限定操作权限，实例内共用素材库。远程认证网关和租户间数据隔离均未部署。

## 工作台与原视频服务

27 个路径，32 个 HTTP 操作。

| 方法 | 路径 | 请求 | 成功状态 | Agent 权限 |
|---|---|---|---|---|
| GET | `/api/capabilities` | — | 200 | — |
| GET | `/api/game/assets` | — | 200 | — |
| PUT | `/api/game/assets/{asset_id}/review` | Review | 200 | — |
| GET | `/api/game/assets/{asset_id}/{member}` | — | 200 | — |
| PUT | `/api/game/characters/{char_id}` | Character | 200 | — |
| GET | `/api/game/characters/{char_id}/export` | — | 200 | — |
| PUT | `/api/game/characters/{char_id}/reference-order` | 数组 | 200 | — |
| POST | `/api/game/characters/{char_id}/references` | multipart/form-data | 201 | — |
| POST | `/api/game/generate` | 数组 | 201 | — |
| POST | `/api/game/jobs/{job_id}/process` | Recipe | 201 | — |
| GET | `/api/game/library` | — | 200 | — |
| POST | `/api/game/preview` | Task | 200 | — |
| GET | `/api/game/production` | — | 200 | — |
| PUT | `/api/game/production` | Policy | 200 | — |
| POST | `/api/game/projects` | Project | 201 | — |
| POST | `/api/game/projects/{project_id}/characters` | Character | 201 | — |
| GET | `/api/game/references/{ref_id}` | — | 200 | — |
| PUT | `/api/game/references/{ref_id}` | Reference | 200 | — |
| DELETE | `/api/game/references/{ref_id}` | — | 204 | — |
| GET | `/api/gpu` | — | 200 | — |
| POST | `/api/gpu/release` | — | 200 | — |
| GET | `/api/health` | — | 200 | — |
| POST | `/api/jobs` | multipart/form-data | 201 | — |
| GET | `/api/jobs` | — | 200 | — |
| GET | `/api/jobs/{job_id}` | — | 200 | — |
| DELETE | `/api/jobs/{job_id}` | — | 204 | — |
| POST | `/api/jobs/{job_id}/cancel` | — | 200 | — |
| POST | `/api/jobs/{job_id}/regenerate` | — | 201 | — |
| GET | `/api/jobs/{job_id}/result` | — | 200 | — |
| GET | `/api/loras` | — | 200 | — |
| GET | `/api/models` | — | 200 | — |
| GET | `/api/system` | — | 200 | — |

## Agent v1

34 个路径，41 个 HTTP 操作。

| 方法 | 路径 | 请求 | 成功状态 | Agent 权限 |
|---|---|---|---|---|
| POST | `/api/v1/animations` | Batch + 幂等键 | 202 | generate |
| GET | `/api/v1/assets` | — | 200 | read |
| GET | `/api/v1/assets/{asset_id}/contact.jpg` | — | 200 | read |
| POST | `/api/v1/assets/{asset_id}/feedback` | Feedback + 幂等键 | 201 | feedback |
| GET | `/api/v1/assets/{asset_id}/feedback` | — | 200 | read |
| GET | `/api/v1/assets/{asset_id}/quality` | — | 200 | read |
| GET | `/api/v1/assets/{asset_id}/{member}` | — | 200 | read |
| POST | `/api/v1/batches` | Batch + 幂等键 | 202 | generate |
| GET | `/api/v1/batches` | — | 200 | read |
| GET | `/api/v1/batches/{batch_id}` | — | 200 | read |
| PATCH | `/api/v1/batches/{batch_id}` | BatchControl | 200 | generate |
| GET | `/api/v1/batches/{batch_id}/export` | — | 200 | read |
| GET | `/api/v1/capabilities` | — | 200 | read |
| PUT | `/api/v1/characters/{char_id}` | Character | 200 | library |
| GET | `/api/v1/characters/{char_id}` | — | 200 | read |
| GET | `/api/v1/characters/{char_id}/export` | — | 200 | read |
| PUT | `/api/v1/characters/{char_id}/reference-order` | 数组 | 200 | library |
| POST | `/api/v1/characters/{char_id}/references` | multipart/form-data + 幂等键 | 201 | library |
| GET | `/api/v1/costs` | — | 200 | read |
| GET | `/api/v1/gpu` | — | 200 | read |
| GET | `/api/v1/library` | — | 200 | read |
| GET | `/api/v1/loras` | — | 200 | read |
| GET | `/api/v1/models` | — | 200 | read |
| GET | `/api/v1/openapi.json` | — | 200 | read |
| POST | `/api/v1/preview` | Task | 200 | read |
| POST | `/api/v1/projects` | Project + 幂等键 | 201 | library |
| GET | `/api/v1/projects/{project_id}` | — | 200 | read |
| PUT | `/api/v1/projects/{project_id}` | Project | 200 | library |
| POST | `/api/v1/projects/{project_id}/characters` | Character + 幂等键 | 201 | library |
| GET | `/api/v1/queue` | — | 200 | read |
| GET | `/api/v1/references/{ref_id}` | — | 200 | read |
| PUT | `/api/v1/references/{ref_id}` | Reference | 200 | library |
| DELETE | `/api/v1/references/{ref_id}` | — | 204 | library |
| GET | `/api/v1/system` | — | 200 | read |
| GET | `/api/v1/tasks/{job_id}` | — | 200 | read |
| POST | `/api/v1/tasks/{job_id}/cancel` | — | 200 | generate |
| POST | `/api/v1/tasks/{job_id}/process` | Recipe + 幂等键 | 201 | process |
| GET | `/api/v1/tasks/{job_id}/result` | — | 200 | read |
| POST | `/api/v1/tasks/{job_id}/retry` | + 幂等键 | 202 | generate |
| GET | `/api/v1/tasks/{job_id}/versions` | — | 200 | read |
| GET | `/api/v1/workflows` | — | 200 | read |

完整请求类型、字段约束和认证头见 [OpenAPI 契约](agent-openapi.json)。[CLI、SDK 与 HTTP 调用示例](agent-api.md) 覆盖从上传到导出的连续操作。
