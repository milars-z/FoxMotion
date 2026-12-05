# 本地开发与 Pod 恢复

## Windows

在仓库根目录运行 `powershell -ExecutionPolicy Bypass -File .\scripts\dev_windows.ps1`，打开 http://127.0.0.1:5173/?studio=game 。如果使用已构建的前端，运行 `python -m backend` 和 `python -m backend.worker` 后访问 http://127.0.0.1:7860/?studio=game 。开发默认使用 Mock。FFmpeg 和 ffprobe 需要在 PATH 中，现有 requirements 已包含 Pillow 和 NumPy。

纯色和柔边抠图可直接使用。AI 抠图在 Studio 的 Python 环境安装 onnxruntime，并将环境变量 FOXMOTION_U2NETP 指向本地 u2netp.onnx。Pod 默认路径是 /workspace/models/u2netp.onnx。此次测试使用 CPU ONNX Runtime 1.32.0，权重约 4.6 MB，来自 rembg 发布的 U2NETP 转换，MD5 与上游记录 8e83ca70e441ab06c318d82300c84806 一致。模型文件单独配置。上游代码和推理实现见 [U²-Net](https://github.com/xuebinqin/U-2-Net) 和 [rembg 模型会话](https://github.com/danielgatis/rembg/blob/main/rembg/sessions/u2netp.py)。

## RunPod

原始环境的挂载约束、配套运行时、Comfy 检出和数据库恢复顺序见 [历史快速恢复](../RUNPOD_QUICK_RESTORE.md)。本次以 92388c0 恢复容器，runtime ID 为 20261125T170005Z-5d466095，历史数据快照为 20261125T170005Z-d3da746800da44feb2872cb4793a923f。恢复输出缺失数为零。八个权重文件均在卷上，按清单核对了大小。

本机使用 `scripts/connect_runpod.ps1 -PodAddress <直连IP> -SshPort <直连端口>` 建立 SSH 隧道，浏览器访问 http://127.0.0.1:17860/?studio=game 。API 和 ComfyUI 均监听 Pod 回环地址。

## 发布与备份

从已恢复的历史运行环境切到当前 Git 发布版时，可以在容器盘另建检出目录，复用已核对的部署配置和持久卷。在 Pod 执行下列命令。先确认没有正在运行的生成任务；示例 `previous` 指向已恢复且可用的安装。新目录需事先不存在。

```bash
set -e
previous=/opt/projects/FoxMotion
release=/opt/projects/FoxMotion-game-studio
test ! -e "$release"
git clone --branch deploy/runpod --single-branch https://github.com/milars-z/FoxMotion.git "$release"
install -m 600 "$previous/deploy/runpod/.env" "$release/deploy/runpod/.env"
cd "$release"
bash deploy/runpod/check_env.sh
bash "$previous/deploy/runpod/stop.sh"
bash deploy/runpod/bootstrap.sh
plugin=/opt/video-runtime/comfy/custom_nodes/foxmotion_runtime
if test -L "$plugin" && test "$(readlink -f "$plugin")" = "$previous/deploy/runpod/foxmotion_runtime"; then
    ln -sfn "$release/deploy/runpod/foxmotion_runtime" "$plugin"
fi
bash deploy/runpod/start.sh
curl -fsS http://127.0.0.1:7860/api/system
```

启动脚本按检出目录生成 Supervisor 和 ComfyUI 插件路径。上面的 `plugin` 使用默认运行目录，自定义部署应换成实际 `RUNTIME_DIR`。服务回退时将该已知链接指回旧检出，再从旧目录启动。后续启动均从选定的发布目录执行。

历史增量包的恢复方式如下。当前 Git 分支和纯源码 ZIP 已包含 Game Studio 的完整代码。

Windows 在 frontend 下执行 `npm run build` 后，执行 `python scripts/game_release.py <Pod配套源码提交> <新文件.tar.gz>`。发布包只包含指定项目文件的 Git 差异、静态页面及逐文件 SHA-256 清单。使用 tar 在新的暂存目录解包，核对 release.json 中每个成员的 SHA-256，然后在匹配的、干净的 Pod 检出上运行 `git apply --check changes.patch` 和 `git apply --index changes.patch`（为补丁使用绝对路径）。提交改动后复制 dist/assets 内容，最后替换 frontend/dist/index.html。在任务结束后通过历史 supervisor 配置重启 api、worker。原推理环境及其模型缓存可以继续运行。

持久卷的 /workspace/project/game-studio/ 保存了本次可重新应用到基线的发布包。使用 `bash deploy/runpod/backup.sh` 为更新后的 SQLite、角色图库、引用的输入和已完成的动画 ZIP 创建新快照。成片位于 /workspace/outputs。恢复含游戏资产的新数据快照前先应用 Game Studio 代码，使 restore.sh 能识别 game/<UUID>/asset.zip。临时上传和保密成片维持原有清理流程。

本次含狐法师的还原点为 `20261205T073451Z-6d8da0fc2fb649c8baf46310c93a748b`。同一持久目录中的 `restore-20261205-fox.json` 记录配套的源基线、增量包、包哈希和数据快照 ID，便于下次换容器时配对恢复。

## 可复现验收

恢复带 AI 去底的环境时，可在同架构的 Linux CPython 3.12 Studio 环境中复用已备份的 wheel。切换到 `/workspace/project/game-studio/onnxruntime-1.32.0-linux`，运行 `sha256sum -c SHA256SUMS`，再运行 `/opt/video-runtime/studio/bin/python -m pip install --no-index --find-links . -r pins.txt`。权重位于持久卷 `/workspace/models/u2netp.onnx`。

需要验证实际成品时可在 Windows 运行下面的命令。使用本机已有的 Godot 路径，并将示例 ZIP、GIF 路径换成目标文件。对照按第一份动画的帧时钟播放，分别保留每份素材的原始统计。

```powershell
python scripts/verify_game_packages.py green.zip white.zip --godot D:/Godot/Godot_v4.6.1-stable_win64_console.exe
python scripts/game_compare.py comparison --clip FrameSprite sample.gif --clip FoxMotion-green green.zip --clip FoxMotion-white white.zip
```

`scripts/game_acceptance.py prepare --directory data/game-smoke` 建立独立样例项目、角色和三张程序绘制的原创参考图。`submit` 在同一地址发起单图行走、多视角行走、武器攻击、施法和多段攻击。每次明确调用 submit 才开始生成。`collect` 根据目录中的 receipt 下载每次成功的资源包，可恢复中断的收集。可用 --url 指向本地 Mock 服务。Godot 真机导入测试使用环境变量 GODOT_BIN 指向 Godot 4 的可执行文件，然后运行 `python -m pytest -q tests/test_game_export.py`。
