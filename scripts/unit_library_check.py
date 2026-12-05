"""Verify game-facing resources and provide an offline review player."""

import html
import itertools
import json
import re
from urllib.parse import quote

import numpy as np
from PIL import Image

from scripts.unit_library import (
    INDEX,
    PIVOT,
    SIDES,
    SIZE,
    file_hash,
    inside,
    read,
    write,
)


def appearance(image):
    thumb = image.resize((112, 88)).convert("RGBA")
    result = Image.new("RGBA", thumb.size, (45, 49, 59, 255))
    result.alpha_composite(thumb)
    return np.asarray(result.convert("RGB"), dtype=np.int16)


def validate_clip(folder, c):
    dest = inside(folder, c["path"])
    if "master" in c and file_hash(inside(dest, c["master"])) != c["master_sha256"]:
        raise ValueError(f"母片指纹不符 {dest}")
    if "raw" in c and file_hash(inside(dest, c["raw"])) != c["source_sha256"]:
        raise ValueError(f"生成原片指纹不符 {dest}")
    ra, la = [read(dest / s / "animation.json") for s in SIDES]
    durations = ra["frame_durations_ms"]
    if (
        durations != la["frame_durations_ms"]
        or sum(durations) != c["duration_ms"]
        or len(durations) != c["frames"]
    ):
        raise ValueError(f"帧时钟不一致 {dest}")
    if c["mode"] in ("角色", "幻象", "叠加") and (
        tuple(c["frame_size"]) != SIZE or tuple(c["pivot_px"]) != PIVOT
    ):
        raise ValueError(f"角色坐标不符 {dest}")
    for side, meta in zip(SIDES, (ra, la)):
        if (meta["frame_size"], meta["pivot_px"], meta["frame_count"]) != (
            c["frame_size"],
            c["pivot_px"],
            len(durations),
        ):
            raise ValueError(f"逐帧元数据不符 {dest}/{side}")
        with Image.open(dest / side / "preview.gif") as gif:
            elapsed = 0
            for i in range(gif.n_frames):
                gif.seek(i)
                elapsed += gif.info.get("duration", 0)
            if abs(elapsed - sum(durations)) > 6 or list(gif.size) != c["frame_size"]:
                raise ValueError(
                    f"动图尺寸或时间不符 {dest}/{side} {elapsed}/{sum(durations)}"
                )
    seq = [sorted((dest / s / "frames").glob("*.png")) for s in SIDES]
    if [len(v) for v in seq] != [len(durations)] * 2:
        raise ValueError(f"帧文件数量不符 {dest}")
    pictures = []
    for i, (a, b) in enumerate(zip(*seq, strict=True)):
        with Image.open(a) as right, Image.open(b) as left:
            if any(
                x.mode != "RGBA" or list(x.size) != c["frame_size"]
                for x in (right, left)
            ):
                raise ValueError(f"像素格式不符 {a}")
            if (
                right.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes()
                != left.tobytes()
            ):
                raise ValueError(f"镜像不符 {b}")
            if a.stem != f"frame_{i:03}" or a.name != b.name:
                raise ValueError(f"序列断号 {a}")
            if c["loop"] and c["kind"] != "branch":
                pictures.append(appearance(right))
    if not pictures:
        return None
    delta = lambda a, b: float(np.abs(a - b).mean())
    return {
        "seam": round(delta(pictures[-1], pictures[0]), 3),
        "largest_step": round(
            max([0, *[delta(a, b) for a, b in itertools.pairwise(pictures)]]), 3
        ),
    }


def verify(root):
    index = read(root / INDEX)
    cfg = read(root / "定标.json")
    units = [item["id"] for item in index["units"]]
    expected = {
        key
        for key, value in cfg.items()
        if isinstance(value, dict) and "actions" in value
    }
    if not units or len(set(units)) != len(units) or set(units) != expected:
        raise ValueError("发布目录与定标表中的单位不一致")
    if file_hash(root / index["design"]) != cfg["design_sha256"]:
        raise ValueError("设计册指纹不符")
    report = {
        "canvas": list(SIZE),
        "pivot_px": list(PIVOT),
        "units": [],
        "frames": 0,
        "primary": 0,
        "branches": 0,
    }
    for item in index["units"]:
        unit = read(inside(root, item["manifest"]))
        folder = inside(root, item["name"])
        titles = {c["title"] for c in unit["clips"] if c["kind"] != "branch"}
        required = set(cfg[item["id"]]["actions"])
        if "hover" in cfg[item["id"]]:
            required.add(cfg[item["id"]]["idle"]["action"])
        if titles != required or (unit["id"], unit["name"]) != (
            item["id"],
            item["name"],
        ):
            raise ValueError(f"单位动作清单不完整 {folder}")
        if file_hash(folder / "原画.png") != unit["reference_sha256"]:
            raise ValueError(f"立绘指纹不符 {folder}")
        tres = (folder / "单位动画.tres").read_text("utf-8")
        ext = re.findall(
            r'^\[ext_resource type="Texture2D" path="([^"]+)" id="([^"]+)"\]$',
            tres,
            re.MULTILINE,
        )
        used = set(re.findall(r'ExtResource\("([^"]+)"\)', tres))
        if used != {key for _, key in ext} or len(used) != len(ext):
            raise ValueError(f"Godot 纹理引用不完整 {folder}")
        if any(not inside(folder, path).is_file() for path, _ in ext):
            raise ValueError(f"Godot 纹理缺失 {folder}")
        unit_report = {
            "name": unit["name"],
            "id": unit["id"],
            "idle": unit["idle"],
            "loops": {},
            "calibration": {},
        }
        for c in unit["clips"]:
            result = validate_clip(folder, c)
            report["frames"] += c["frames"] * 2
            report["branches" if c["kind"] == "branch" else "primary"] += 1
            if result:
                unit_report["loops"][c["title"]] = result
            if c["kind"] != "branch":
                point = cfg[unit["id"]]["actions"].get(
                    c["title"], cfg[unit["id"]].get("hover")
                )
                span = point["measure"][2]
                unit_report["calibration"][c["title"]] = [
                    span,
                    round(c["scale"] * span, 2),
                ]
        alias = unit["idle"]
        c = next(c for c in unit["clips"] if c["title"] == alias["action"])
        if "frame" in alias and not -c["frames"] <= alias["frame"] < c["frames"]:
            raise ValueError(f"待机姿态索引无效 {folder}")
        if "frame" not in alias:
            metrics = unit_report["loops"][alias["action"]]
            if metrics["seam"] > max(1, metrics["largest_step"]) * 1.15:
                raise ValueError(f"待机循环接点跳变 {folder} {metrics}")
        report["units"].append(unit_report)
    write(root / "验收.json", report)
    return {k: (len(v) if k == "units" else v) for k, v in report.items()}


def link(path, label):
    return '<a href="' + quote(path, safe="/") + '">' + html.escape(label) + "</a>"


def gallery(root):
    index = read(root / INDEX)
    sections = []
    library = []
    for record in index["units"]:
        unit = read(inside(root, record["manifest"]))
        folder = unit["name"]
        rows = []
        options = []
        for c in unit["clips"]:
            rel = folder + "/" + c["path"] + "/"
            links = [
                link(rel + s + "/preview.gif", s + " GIF")
                + " "
                + link(rel + s + "/frames/", "透明帧")
                for s in SIDES
            ]
            if c.get("master"):
                links.insert(0, link(rel + c["master"], "制作母片"))
            if c.get("raw"):
                links.insert(0, link(rel + c["raw"], "生成原片"))
            rows.append(
                "<li>" + html.escape(c["title"]) + "　" + " · ".join(links) + "</li>"
            )
            if c["mode"] == "角色":
                m = read(root / rel / SIDES[0] / "animation.json")
                options.append(
                    {
                        "title": c["title"],
                        "path": rel,
                        "ms": m["frame_durations_ms"],
                        "loop": m["loop"],
                    }
                )
        library.append({"name": folder, "idle": unit["idle"], "options": options})
        sections.append(
            "<details><summary>"
            + html.escape(record["id"] + " " + folder)
            + "</summary><p>"
            + " · ".join(
                link(folder + "/" + f, l)
                for f, l in (
                    ("同点切换.gif", "同点切换"),
                    ("单位.tscn", "Godot 场景"),
                    ("原画.png", "原画"),
                    ("运行规则.json", "触发规则"),
                )
            )
            + "</p><ul>"
            + "".join(rows)
            + "</ul></details>"
        )
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>初火研究院 · 单位动作</title><style>*{box-sizing:border-box}body{max-width:1050px;margin:24px auto;padding:0 18px;color:#e5ebef;background:#19242b;font:16px/1.6 system-ui}a{color:#8ddccc}button,select{font:inherit;padding:4px 8px;margin:4px}canvas{display:block;width:min(100%,448px);height:auto;background:#2d313b}details{border-top:1px solid #455766;padding:8px}summary{cursor:pointer}label{display:inline-block}</style>
<h1>初火研究院 · 动作切换</h1><label>单位 <select id="unit"></select></label><label>动作 <select id="action"></select></label><label>朝向 <select id="side"><option>右向</option><option>左向</option></select></label>
<button id="idle">回到待机</button><canvas width="448" height="352"></canvas><p>十字线标记单位的游戏坐标。单次动作结束后保持末帧，可在同一点切换或重复播放待机。</p>
<main>SECTIONS</main><script>
const bank=DATA, person=document.querySelector("#unit"), act=document.querySelector("#action"), side=document.querySelector("#side"), cv=document.querySelector("canvas"), cx=cv.getContext("2d");
let ticket=0, handle=0;
function loadImage(url){return new Promise((ok,fail)=>{const im=new Image();im.onload=()=>ok(im);im.onerror=fail;im.src=url})}
async function play(){
 const id=++ticket; clearTimeout(handle);
 const u=bank[+person.value], idle=act.value==="@", a=u.options.find(c=>c.title===(idle?u.idle.action:act.value));
 let ids=a.ms.map((_,i)=>i);
 if(idle && u.idle.frame!=null) ids=[ids.at(u.idle.frame)];
 const images=await Promise.all(ids.map(i=>loadImage(a.path+side.value+"/frames/frame_"+String(i).padStart(3,"0")+".png")));
 if(id!==ticket)return;
 function frame(n){if(id!==ticket)return;cx.clearRect(0,0,448,352);cx.strokeStyle="#626b79";cx.beginPath();cx.moveTo(0,282.5);cx.lineTo(448,282.5);cx.moveTo(224.5,275);cx.lineTo(224.5,292);cx.stroke();cx.drawImage(images[n],0,0);
 if(images.length>1 && (n+1<images.length||idle||a.loop))handle=setTimeout(()=>frame((n+1)%images.length),a.ms[ids[n]])}frame(0)
}
function select(){act.replaceChildren(new Option("待机","@"),...bank[+person.value].options.map(c=>new Option(c.title,c.title)));play()}
person.replaceChildren(...bank.map((u,i)=>new Option(u.name,i)));person.onchange=select;act.onchange=side.onchange=play;document.querySelector("#idle").onclick=()=>{act.value="@";play()};select();
</script></html>"""
    (root / "index.html").write_text(
        page.replace("SECTIONS", "".join(sections)).replace(
            "DATA", json.dumps(library, ensure_ascii=False).replace("<", "\\u003c")
        ),
        encoding="utf-8",
    )
    return root / "index.html"
