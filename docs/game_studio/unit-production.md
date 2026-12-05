# 按单位设计册批量生产

在 FoxMotion 工作区运行 `scripts/unit_production.py`。本机使用工作区 Python、FFmpeg 和现有 SSH 隧道，GPU 使用既有 v1 API、任务队列和 Ref2VA Turbo。素材、请求、回执和审片结论都写入指定素材目录。仓库的 `assert/` 已由 Git 忽略。

## 编排输入

素材目录存放设计 Markdown、`_生产/编排.json`，以及各单位的参考图。编排格式版本是 1。根字段为 `schema`、`project`、`design`、可选的 `design_sha256` 和 `units`。设计章节标题采用 `## F01 · 单位名`，章节中的动作段落采用 `- **标题** 正文`。编排器从设计书校验单位编号、名字、引用的段落和本地参考路径。

每个单位提供 `id`、`name`、`props`、`reference`、`actions` 和 `excluded`。五个基础动作键分别为 `walk`、`idle`、`attack`、`skill`、`death`。适用动作填写其 `brief`、`sections`（本单位段落序号，从零开始）、`loop`、`duration` 和 `resolution`。不适用动作在 `excluded` 填写设计理由。外部文本模型可以撰写这份编排。外部图像模型可将经过核对的向右侧面画板放入每个单位的 `reference` 路径。原画位于单位目录的 `参考/原画.png`，用于并排审片。

## 本地执行

以下命令在仓库根目录执行。脚本会建立以单位名命名的目录，并在各目录保存已引用的设计段落。重连后可重复执行相同的提交命令。班次名称、角色、参考图和动作配置组成幂等范围，断线重放沿用落盘请求与原始预算。已核对导入的动作会跳过生成。

```powershell
$unitsRoot = '.\data\production\next-unit-book'
$python = '.\.venv\Scripts\python.exe'
& $python scripts/unit_production.py plan $unitsRoot
& $python scripts/unit_production.py reuse $unitsRoot --units F01 --action walk --source data/side-batch-02/final/F01/walk --note '已核对原片、低持直剑和交替步态'
& $python scripts/unit_production.py submit $unitsRoot --units F01 F02 --hours-per-task 0.07 --token-file .private/phase6/agent.token
& $python scripts/unit_production.py collect $unitsRoot --units F01 F02 --poll 18 --token-file .private/phase6/agent.token
& $python scripts/unit_production.py handoff $unitsRoot
& $python scripts/unit_production.py report $unitsRoot
```

准备好设计与参考后，`run` 可一次完成提交、轮询、下载、双向导出、审片交接和索引。省略 `--units` 会覆盖整本。每个单位形成一个批次，每批预算为缺失动作数乘以 `--hours-per-task`，单位为 GPU 小时。工具关闭自动重试。请求已经冻结后，使用新的生产目录发起有意的新版制作。已有作品保留原片和对应的视觉核对理由；导入只复制，不移动源目录。

## 审片和外部模型交接

本地 `index.html` 按单位列出原片、双向 GIF 和 RGBA 帧。右向来自真实原片，左向为整帧镜像。对于有固定解剖持械侧、非对称徽章或技能发射挂点的单位，需要在游戏内独立核对镜像表现。每一方向的 `animation.json` 包含源帧、时序、锚点和循环标记。死亡动作的游戏元数据使用单次播放，GIF 重播供检查。

`handoff` 生成八个源姿势与原画的联系图，以及 `_生产/审片交接.json`。外部视觉模型可读取该索引、完整原片、透明帧和逐单位设计，再提交符合索引内 JSON Schema 的结论。核对武器的握点和形状、双脚接触和交替、飞行单位高度、事件是否发生在指定帧、终止姿势及循环接缝。合格施法次数、战斗计时、目标筛选和是否造成伤害由战斗系统决定，动画可提供已复核的表现事件。一次基础技能样片可覆盖主分支，受控中断、条件补击或另一个目标分支需要单独核对与制作。

```powershell
& $python scripts/unit_production.py review $unitsRoot --decision .\review.json
& $python scripts/unit_production.py report $unitsRoot
```

决策字段为 `unit`、`action`、`source_sha256`、`reviewer`、`verdict`、`observations`、`events`。每项事件包含 `name` 和 `source_frame`。工具核对原片哈希及源帧是否已导出，写入对应导出帧号和游戏内毫秒位置。可选结论为「可用候选」「需后处理」「需重新生成」「待人工判断」。正式验收沿用 Game Studio 的人工入口。

## 静音视频和定向返修

Game Studio 生成无音轨 MP4。H3 使用联合视听潜变量，工作流断开成片音频解码与封装。已有原片用 FFmpeg 直接复制压缩视频流，逐包比对画面和时间戳。运行 `silent` 可批量处理当前素材库及所有保留版本。`verify` 校验每个适用动作的双向 RGBA、像素镜像、GIF 时间、视频流和来源，在 `_生产/导出校验.json` 写入实测数量。音轨记录保留原始生产哈希和静音文件哈希，`source.sha256` 可核对当前 MP4。GIF 和 PNG 沿用视频时间轴。

每个单位可用 `导出设置.json` 指定色键 `tolerance`、`softness`、`border_only` 和 `clean_magenta_glow`。透明材质或与背景接近的道具，应在深浅底上对照。

```powershell
& $python scripts/unit_production.py silent $unitsRoot
& $python scripts/unit_production.py retake $unitsRoot --take .\gpu-revision.json --token-file .private/phase6/agent.token
& $python scripts/unit_production.py rekey $unitsRoot --take .\matte-revision.json
& $python scripts/unit_production.py select $unitsRoot --take .\matte-revision.json --note '逐帧核对形状、透明度和源时间'
& $python scripts/unit_production.py handoff $unitsRoot
& $python scripts/unit_production.py report $unitsRoot
```

两种返修单均有 `unit`、`action`、`version`（如 v2）、`source_sha256`。GPU 返修另给 `instruction`、单位内相对路径数组 `references`、`seed`，可指定 `priority`。每次提交一个可恢复的单任务批次。CPU 返修另给 `tolerance`、`softness`，可指定 `border_only` 和 `clean_magenta_glow`，复用当前原片和源帧。两者均保留旧版。只有显式选择后，新版才出现在审片页主链接。审片返回的 `version` 使用交接索引内的值，可区分对同一原片的不同抠图。

## V2 具名动作与多分支交接

V2 从 `_生产/V2/编排.json` 读取设计文件的 SHA-256、逐单位原画与向右画板、单位名和有序动作列表。每条动作保留设计标题，`kind` 指定导出类别。一个单位可以有多个同类别的独立动作。程序直接对照 Markdown 的单位标题与“制作 N 条”行，检查名称、顺序、数量和旧素材路径。

```powershell
& $python -m scripts.unit_edition check $unitsRoot
& $python -m scripts.unit_edition submit $unitsRoot --units F02 F12 --token-file .private/phase6/agent.token
& $python -m scripts.unit_edition collect $unitsRoot --units F02 F12 --token-file .private/phase6/agent.token
& $python -m scripts.unit_edition retake $unitsRoot --spec .\revision.json --token-file .private/phase6/agent.token
& $python -m scripts.unit_edition clock $unitsRoot --spec .\timing.json
& $python -m scripts.unit_edition gallery $unitsRoot
& $python -m scripts.unit_edition publish $unitsRoot
```

每个具名动作在单位的 V2 目录中保留自己的导出或复用映射。`当前导出.json` 指向选定候选。定向复拍单包括 `unit`、`title`、`version`、`source_sha256`、`reference`、`instruction`、`seed`。时序单在 `unit`、`title` 外提供 `clock`，其中 `source_sha256` 绑定源片，`anchors` 指定帧与目标毫秒，`events` 指定帧和事件名。原片和剪辑母片均为静音 MP4。游戏按各方向的 animation.json 播放，GIF 循环用于审片。

发布前在每条动作的 `V2复核.json` 保存候选来源哈希、素材库内相对路径 `package`、核对结论 `verdict` 和观察记录。发布会验证原片、逐帧 RGBA 镜像、GIF 时间及复核绑定。当动作有 `分支与叠加/索引.json` 时，一并展示派生预览。发布首页后仍可从“上一版素材库”查看旧作品。战斗端按设计判断条件，发出命中、返还、出画等事件，并单独控制投射物与幻象寿命。

原片将白底留在肢体或装备的空隙内时，可用 `inner` 对固定裁框动作做局部修订。`--spec` 提供 `unit`、`title` 和 `matte`，后者可直接取自成品的 `内孔修订单.json`。关键帧号按原始视频计，跟踪多边形用右向透明画布的像素坐标表示，遮挡闭合时结束该段。命令生成原分辨率的静音正片、左右 GIF 和透明帧。先用深浅底核对空隙及白甲高光，再用 `select` 选择候选并发布。

### 发布可直接切换的游戏素材

`assert/game_assert` 为游戏现行版。`index.html` 可以离线逐帧播放，固定地线上的十字表示同一个单位坐标。每个单位目录包含原画、制作母片、逐动作的左右向 PNG 和 GIF、运行规则，以及可直接拖入 Godot 4 场景的 `单位.tscn`。使用同一节点的 `play("待机_right")` 或 `play("动作名_left")` 切换。自有渲染器按 `animation.json` 的 `pivot_px` 和毫秒时长绘制整张纹理。透明边距是角色坐标的一部分。独立特效使用自己的落点，演示合成片另有画布。

在制作工作副本中保留候选并生成已核对的审片交接。以当前版的 `定标.json` 为起点，为每个新镜头记录右向源帧上的支撑点或悬浮参照点，以及与同角色其他动作相同的解剖部位跨度。`measure` 依次为参照点 x、y、跨度像素，`target` 为发布后的目标跨度。输入绑定母片及第一张透明帧的指纹。倒地动作取起势定标，整段使用同一次等比变换。叠加层使用所属身体的坐标，跨角色的幻象使用幻象角色的坐标。静态待机可以引用收招末帧，循环待机要复看尾帧接首帧。

```powershell
& $python -m scripts.unit_library build $制作工作目录 $新候选目录 $定标文件
& $python -m scripts.unit_library check $新候选目录
.\scripts\publish_unit_library.ps1 -AssetRoot .\assert -Stage $新候选目录 -Python $python
```

候选目录使用尚不存在的路径。发布会先验证透明帧、镜像、GIF 时长、母片与纹理引用，将上一整个现行版移入 `assert/bin/时间戳/game_assert`，再整体切换。参考图库中已确认的替换立绘也在同一归档中保留。后续复拍应在制作副本内操作，归档保留当时的参考图、请求与筛选记录。

引擎回归可用独立 Godot 4 测试项目运行。将发布目录内容复制到该项目根目录，导入纹理，把 `scripts/check_unit_library.gd` 复制到根目录。执行 `godot --headless --path <测试项目> --import` 后，运行 `godot --headless --path <测试项目> --script res://check_unit_library.gd`。程序在固定世界坐标遍历全部单位场景、动画和纹理，再让每个单位的左右向待机各播放两个周期。结果在标准输出中以 `FOXMOTION_GODOT` 开头。

额度审计员使用同一支双端笔。行走参考取竖笔抬高、前鞋与笔尾有空隙的姿势。记账看尖端短划，退款看宽端压下并离开纸面。票据可以在身前直接显现，死亡时从身体外侧的空处散落。使用独立纸层时，逐帧检查它与人体及笔杆的遮挡，只在书写和盖章的接触处允许交叠。需要交接原片的动作在单位清单内记录 `raw`、`source_sha256` 和制作母片，审片页可分别播放两者。
