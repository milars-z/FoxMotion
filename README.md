# FoxMotion 游戏动画工作台

FoxMotion 把角色原画和动作描述生成静音动画，可预览原片、编辑时间轴、去底并导出透明帧、GIF、Sprite Sheet 和 Godot 4 资产。Windows 可以用 CPU Mock 跑通制作流程。生成角色美术使用已配置模型的 RunPod，通过 SSH 隧道从同一个网页操作。

## 取得生成器

发布分支为 `deploy/runpod`。首次在 PowerShell 中执行以下命令。若已在本项目目录或已解压源码备份，直接进入相应的启动步骤。

```powershell
git clone --branch deploy/runpod --single-branch https://github.com/milars-z/FoxMotion.git
cd FoxMotion
```

## 用已有 RunPod 开始生成

1. 在 RunPod 启动挂有原工作卷的 Pod。从 Connect 复制当前的 SSH 直连地址和端口。在 Windows 项目目录执行以下命令，隧道窗口保持打开。脚本默认使用当前用户的 `~/.ssh/id_ed25519`，可用 `-IdentityFile` 指向其他私钥。

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\connect_runpod.ps1 -PodAddress (Read-Host 'Pod 直连地址') -SshPort (Read-Host 'SSH 端口')
   ```

2. 在另一个 PowerShell 窗口检查服务。用于真实生成时，第一项应为 `comfyui`，第二项应为 `True`。

   ```powershell
   $studio = Invoke-RestMethod http://127.0.0.1:17860/api/system
   $studio.backend
   $studio.worker.online
   Start-Process 'http://127.0.0.1:17860/?studio=game'
   ```

3. 在「新建项目」中创建项目，填写角色名称并点「保存档案」。上传原画并选择用途，在「动作描述」中填写一个动作，例如“固定侧视镜头，原地向右走一个完整步态，左右脚交替承重”。选择参考图和可用工作流，点「生成动画与游戏资产」。真实 GPU 提交弹出认证时，用户名为 `studio`，密码为本实例已有的操作员令牌。首次签发见下节。
4. 任务完成后，在时间轴核对动作、道具和循环。可复用原视频重新抠图或保存编辑版本，再点「下载完整资产包」。需要角色整包时，在人工检查后点「人工验收通过」和「导出已验收角色包」。

### 服务已停或 Pod 已重置

保留了容器盘和已安装运行环境时，在 **Pod 的 SSH 终端**执行以下命令，再从 Windows 打开隧道。服务仅监听 Pod 回环地址。

```bash
cd /opt/projects/FoxMotion
bash deploy/runpod/start.sh
curl -fsS http://127.0.0.1:7860/api/system
```

首次建立网页操作员时，在运行 API 的同一检出目录和数据配置下执行。默认数据目录如下，自定义实例改用实际的 `DATA_DIR`。命令只在独占的 SSH 终端运行一次，将输出保存到本人的密码管理器。已有凭据可直接沿用。

```bash
cd /opt/projects/FoxMotion
export DATA_DIR=/opt/video-runtime/data
/opt/video-runtime/studio/bin/python -m backend.agent.tokens issue workstation --scopes operator
```

容器盘被重置时，先挂回原持久卷，按手册恢复配套的 ComfyUI 检出、Python 运行时、模型、工作流及所需的数据快照，再在本发布版构建前端和启动工作台。还原到历史提交的步骤用于还原其配套环境。模型可用性要在 Pod 上核对。恢复与安装命令见 [RunPod 部署](README_RUNPOD.md)、[历史运行环境恢复](docs/RUNPOD_QUICK_RESTORE.md) 和 [Game Studio 恢复](docs/game_studio/deployment.md)。

## 在 Windows 本机试跑

准备 Python 3.12（含 `py` 启动器）、Node.js 22 和 PATH 中的 FFmpeg、ffprobe（含 libx264）。首次启动会建立环境、安装 Python 和前端依赖，并从 `.env.example` 复制默认 Mock 配置。已有 `.env` 会沿用；要运行本地模拟，将其中的 `INFERENCE_BACKEND` 设为 `mock`。

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev_windows.ps1
```

打开 [本机游戏工作台](http://127.0.0.1:5173/?studio=game)，按上面的项目、角色和参考图步骤操作。Mock 使用测试画面验证流程。依赖已安装时，再次启动可在上述命令末尾加 `-SkipInstall`。Ctrl+C 关闭此次启动的网页、API 和 Worker。日志位于 `DATA_DIR/logs`。

## 成品、制作目录与备份

| 位置 | 用途 |
| --- | --- |
| `assert/game_assert/index.html` | 本地现行素材库入口，可离线查看全部单位和切换动作。每个单位用中文本名建目录，动作内有双向 GIF、透明 PNG 及帧时钟；单位根目录有 Godot 场景。 |
| `assert/unit_f/`、`assert/待归类原画/` | 已编号及待归类的输入原画。 |
| `assert/bin/` | 历史版本，供对照和回退。 |
| `data/` | 本地运行数据和制作草稿。新批次使用独立制作目录，验收后再发布到现行素材库。 |
| `backups/source/` | 工作机上的纯源码 ZIP 和 SHA-256。换机器可直接解压启动，素材库、模型和本地凭据分别保管。 |

素材库随制作工作区交付。已有素材可用以下命令复核双向帧、时间轴、锚点、母片指纹和 Godot 纹理引用。发新版时将候选目录和现行库分开，以便归档后切换。[单位批量生产与发布](docs/game_studio/unit-production.md) · [横版动作、道具与落地复核](docs/game_studio/sideview-production.md)

```powershell
.\.venv\Scripts\python.exe -m scripts.unit_library check .\assert\game_assert
```

## Agent 批量生产与开发验收

Python SDK、CLI 和 stdio MCP 复用同一个版本化 API。安装命令为 `python -m pip install -e ".[mcp]"`。准备自己的参考图，修改清单内的相对路径，设置 `FOXMOTION_URL` 和 `FOXMOTION_TOKEN_FILE` 后，用 `foxmotion submit <清单路径> --key <本批次唯一键>` 提交。断线后使用相同的键和清单恢复回执。批量配置、权限和结果下载见 [Agent 接入与示例](docs/game_studio/agent-api.md)、[接口清单](docs/game_studio/agent-inventory.md) 和 [GPU 验收记录](docs/game_studio/phase6-acceptance.md)。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run test:e2e
```

端到端测试使用本机 Edge 和独立 Mock 数据库。原有视频工作台仍可从 Studio 根地址打开。[本地开发](docs/LOCAL_DEVELOPMENT.md) · [工作流导出](docs/WORKFLOW_EXPORT.md) · [ComfyUI 接入](docs/COMFYUI_INTEGRATION.md) · [H3 与 LoRA](docs/README_H3_LORA_INTEGRATION.md) · [架构](docs/ARCHITECTURE.md) · [AWS 部署](docs/AWS_DEPLOYMENT.md) · [安全与备份](docs/SECURITY.md)
