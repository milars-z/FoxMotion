extends SceneTree

var issues: Array[String] = []
var animations_checked := 0
var frames_checked := 0
var idle_instances: Array[AnimatedSprite2D] = []
var loop_counts: Dictionary = {}

func check_unit(unit: Dictionary) -> void:
	var folder := "res://" + str(unit.name) + "/"
	var manifest: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(folder + "单位清单.json"))
	var resource := load(folder + "单位.tscn") as PackedScene
	if resource == null:
		issues.append(folder + " 场景加载失败")
		return
	var sprite := resource.instantiate() as AnimatedSprite2D
	root.add_child(sprite)
	sprite.position = Vector2(401, 317)
	var origin := Vector2(manifest.pivot_px[0], manifest.pivot_px[1])
	var size := Vector2(manifest.frame_size[0], manifest.frame_size[1])
	for motion in sprite.sprite_frames.get_animation_names():
		sprite.play(motion)
		animations_checked += 1
		for i in sprite.sprite_frames.get_frame_count(motion):
			sprite.set_frame_and_progress(i, 0.0)
			var texture := sprite.sprite_frames.get_frame_texture(motion, i)
			if texture == null or texture.get_size() != size or sprite.centered or sprite.to_global(sprite.offset + origin) != Vector2(401,317):
				issues.append(folder + str(motion) + " 纹理或世界锚点不一致")
				break
			frames_checked += 1
	var idle: Dictionary = manifest.idle
	for side in ["right", "left"]:
		var alias := "待机_" + str(side)
		var source := str(idle.action) + "_" + str(side)
		var count := sprite.sprite_frames.get_frame_count(source)
		var expected := 1 if idle.has("frame") else count
		if count < 1 or not sprite.sprite_frames.get_animation_loop(alias) or sprite.sprite_frames.get_frame_count(alias) != expected:
			issues.append(folder + alias + " 待机配置不符")
			continue
		for i in expected:
			var index := posmod(int(idle.get("frame", i)), count)
			if sprite.sprite_frames.get_frame_texture(alias, i) != sprite.sprite_frames.get_frame_texture(source, index):
				issues.append(folder + alias + " 待机贴图不符")
				break
	idle_instances.append(sprite)

func check_idle(side: String) -> void:
	var seconds := 0.0
	var motion := "待机_" + side
	for sprite in idle_instances:
		loop_counts[sprite] = 0
		if not sprite.animation_looped.is_connected(count_loop.bind(sprite)):
			sprite.animation_looped.connect(count_loop.bind(sprite))
		sprite.stop()
		sprite.play(motion)
		var timeline := sprite.sprite_frames
		var duration := 0.0
		for i in timeline.get_frame_count(motion):
			duration += timeline.get_frame_duration(motion,i) / timeline.get_animation_speed(motion)
		seconds = maxf(seconds, duration)
	await create_timer(seconds*2.0 + 0.35).timeout
	for sprite in idle_instances:
		var count := sprite.sprite_frames.get_frame_count(motion)
		if sprite.animation != motion or not sprite.is_playing() or sprite.position != Vector2(401,317) or (count > 1 and loop_counts[sprite] < 2) or (count == 1 and sprite.frame != 0):
			issues.append(str(sprite.get_instance_id()) + motion + " 连播异常")

func count_loop(sprite: AnimatedSprite2D) -> void:
	loop_counts[sprite] = int(loop_counts[sprite]) + 1

func _initialize() -> void:
	call_deferred("run")

func run() -> void:
	var library: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://资源清单.json"))
	for unit in library.units:
		check_unit(unit)
	for side in ["right","left"]:
		await check_idle(side)
	for sprite in idle_instances:
		sprite.free()
	var report := {"engine": Engine.get_version_info().string, "units": library.units.size(), "animations": animations_checked, "frames": frames_checked, "idle_cycles_per_direction": 2, "issues": issues}
	print("FOXMOTION_GODOT ", JSON.stringify(report))
	quit(0 if issues.is_empty() else 1)
