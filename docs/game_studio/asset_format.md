# 动画资产格式 v1

`square_size` 可将一套横幅源视频转为指定边长的方形精灵。处理器对全序列使用同一个裁切窗口和缩放比例，并保留所有可见像素。关闭对齐可保留自然位移。色键的 `despill` 可在 0–1 范围调整半透明边缘去溢色强度。质检中的 `opaque_key_fractions` 记录逐帧不透明前景里接近键色的像素比例，同色的服装和道具也会计入。

一个不可变版本对应一个 asset_id。ZIP 顶层包含 animation.json、sprite_sheet.png、frames/frame_000.png 等透明 PNG、preview.webp、preview.gif、seam.png 和 original.mp4（WebM 源保留其格式）。references/ 保存这次任务实际使用的输入。正式渲染使用 PNG 的 RGBA 通道。

frame_order 是解码抽样集合里的零基索引。source_times 为源视频显示时间戳（秒）。frame_durations 为每帧的播放毫秒，duration 为总播放秒。frame_rects 使用图集像素坐标 [x,y,width,height]，坐标原点在左上。pivot 使用统一画布的归一化坐标；[0.5,1] 代表底部中心。bounds 以单帧像素记录左、上、右、下，右、下边界不包含在矩形内。events 的键是最终时间轴的零基帧号。timeline 编辑会同步移动事件、时长和帧索引。

Godot 4 项目中，将整个动画目录复制到 res:// 的任意子目录。导入后可以直接实例化 animation.tscn，也可将 sprite_frames.tres 拖给 AnimatedSprite2D。前者带锚点偏移、自动播放以及 animation_event 信号；事件可用于命中判定、施法或音效。图集使用相对路径，帧 duration 按毫秒 × fps / 1000 换算。

在工作台对版本点击“人工验收通过”，再导出角色包。character.json 和 references/ 描述角色当前档案，animations/动作/版本 ID/ 保存各自的快照。相同动作的多次验收可以并存。独立特效可以单独建立角色档案或特效动画，在 Godot 作为第二个节点叠加。已经烘焙在视频中的重叠特效需要重新生成独立层或人工拆分。

浅底素材可在动画编辑的去底方法中选择“浅底去白边与地面投影”，或用 `Recipe(segmentation="light_matte", floor_cleanup=1)` 对已有任务的原视频创建 CPU 版本。处理器结合 U²-NetP 遮罩和局部底色估计，恢复轮廓颜色并清理脚下的浅色投影。地面清理强度可在 0 到 1 之间调整。白色鞋尖与投影难以分开时可降低强度，并在深色背景上检查鞋尖和细长道具。

透明 PNG 保存连续 Alpha。GIF 只能表达两档透明度，导出器以 128 为阈值，给透明像素保留独立调色板索引，并按累计时长分配 GIF 的 10 毫秒时间刻度。
