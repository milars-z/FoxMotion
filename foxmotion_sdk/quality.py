"""First-pass quality findings. Visual identity and action require reference comparison."""

from statistics import median

from .models import Feedback, Finding
from .responses import Quality


def screen(report: Quality) -> Feedback:
    if report.status != "completed":
        raise ValueError("需要已完成的资产版本")
    q = report.summary["quality"]
    checks = []

    def mark(name, frames, detail):
        checks.append(
            Finding(
                check=name,
                result="issue" if frames else "pass",
                remedy="postprocess" if frames else "none",
                frames=sorted(set(frames)),
                detail=detail,
            )
        )

    mark("duplicates", q["duplicates"], "相邻 RGBA 帧完全相同的索引。")
    mark(
        "alpha",
        q["empty_frames"] + q["opaque_frames"],
        "检查整帧完全透明或没有透明像素。",
    )
    mark("position", q["jitter_frames"], "检查相邻帧包围盒的横向中心与脚底高度变化。")
    mark("size", q["size_changes"], "检查相邻帧前景包围盒面积变化超过 25% 的位置。")
    colored = [i for i, v in enumerate(q["opaque_key_fractions"]) if v > 0.03]
    checks.append(
        Finding(
            check="background",
            result="uncertain",
            frames=colored,
            remedy="human_review",
            detail="标出不透明区近似底色超过 3% 的帧。需对照原画区分角色配色和残留背景。",
        )
    )
    diffs = q["adjacent_differences"]
    boundary = (
        report.recipe.loop
        and diffs
        and q["seam_difference"] > max(0.05, median(diffs) * 1.5)
    )
    checks.append(
        Finding(
            check="loop",
            result="uncertain" if report.recipe.loop else "pass",
            remedy="human_review" if report.recipe.loop else "none",
            frames=[0, report.summary["frame_count"] - 1] if boundary else [],
            detail=f"首尾差异 {q['seam_difference']:.4f}，需要结合播放节奏观察循环。"
            if report.recipe.loop
            else "配方指定单次播放。",
        )
    )
    for name, detail in [
        ("appearance", "与原画对比脸部、装甲和比例。"),
        ("weapon", "逐帧对比武器形状和握持关系。"),
        ("action", "按动作描述核对准备、执行与恢复。"),
        ("gait", "对行走动作逐帧检查左右脚交替触地。"),
    ]:
        checks.append(
            Finding(
                check=name, result="uncertain", remedy="human_review", detail=detail
            )
        )
    return Feedback(
        findings=checks,
        suggestion="结合参考原画、联系图与原视频补充视觉判断，再提交版本反馈。",
    )
