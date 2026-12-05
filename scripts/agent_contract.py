"""Regenerate the v1 contract and full HTTP inventory without accessing private data."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.api.app import create_app
from backend.agent.api import contract
from backend.config import Settings


def main():
    dst = ROOT / "docs/game_studio"
    with TemporaryDirectory() as tmp:
        app = create_app(
            Settings(_env_file=None, inference_backend="mock", data_dir=Path(tmp))
        )
        full = app.openapi()
        v1 = contract(app)
    (dst / "agent-openapi.json").write_text(
        json.dumps(v1, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    lines = [
        "# Game Studio HTTP 接口审计",
        "",
        "以下清单从 FastAPI 的实际 OpenAPI 路由生成。受信任工作台保留原路径，外部程序使用 v1。运行 `python scripts/agent_contract.py` 可重新生成清单和契约。",
        "",
        "## 审计结果",
        "",
        "| 已有实现 | 调用位置 | Phase 6 补足 |",
        "|---|---|---|",
        "| 项目、角色、多图参考、用途排序、提示词预检、批量提交 | frontend/src/game/Generator.tsx、GameStudio.tsx 与 backend/game/library.py | 复用原事务，增加可重放回执、独立批次号和参数档位 |",
        "| GPU 串行、任务重试、同优先级复用模型、计费 | backend/worker.py、backend/game/production.py 与前端 Production.tsx | 每批暂停、预算中止、明细和可确认的重启接管 |",
        "| 视频抽帧、透明通道、色键/分割、裁切、逐帧编辑、版本与 Godot | frontend/src/game/Editor.tsx、backend/game/queue.py、assets.py、godot.py | CPU 版本提交可重放、联系图、结构化反馈与整批候选包 |",
        "| 人工接受与正式角色包 | backend/game/character_export.py | Agent 只读验收状态、写独立反馈，工作台正式审批使用操作员权限 |",
        "| 状态轮询、媒体下载与原有验收脚本 | backend/api/app.py、scripts/game_acceptance.py | 原脚本使用文件回执；新增脚本验证服务端幂等、SDK、CLI、stdio MCP 和 Godot 包 |",
        "",
        "语义质量（角色一致、武器形状、左右脚和动作含义）仍由可看图的 Agent 或人工复核。工作室 Token 限定操作权限，实例内共用素材库。远程认证网关和租户间数据隔离均未部署。",
        "",
    ]
    for title, paths in [
        (
            "工作台与原视频服务",
            {p: r for p, r in full["paths"].items() if p not in v1["paths"]},
        ),
        ("Agent v1", v1["paths"]),
    ]:
        lines += [
            "## " + title,
            "",
            f"{len(paths)} 个路径，{sum(map(len, paths.values()))} 个 HTTP 操作。",
            "",
            "| 方法 | 路径 | 请求 | 成功状态 | Agent 权限 |",
            "|---|---|---|---|---|",
        ]
        for path, operations in sorted(paths.items()):
            for method, op in operations.items():
                media = op.get("requestBody", {}).get("content", {})
                schema = media.get("application/json", {}).get("schema", {})
                kind = schema.get("$ref", "").split("/")[-1] or (
                    "数组" if schema.get("type") == "array" else "、".join(media)
                )
                if (
                    path.endswith("/references")
                    and method == "post"
                    or path == "/api/jobs"
                    and method == "post"
                ):
                    kind = "multipart/form-data"
                if any(
                    x["name"] == "Idempotency-Key" and x.get("required")
                    for x in op.get("parameters", [])
                ):
                    kind = (kind + " + 幂等键").strip()
                success = ", ".join(k for k in op["responses"] if k.startswith("2"))
                lines.append(
                    f"| {method.upper()} | `{path}` | {kind or '—'} | {success} | {op.get('x-foxmotion-scope','—')} |"
                )
        lines += [""]
    lines += [
        "完整请求类型、字段约束和认证头见 [OpenAPI 契约](agent-openapi.json)。[CLI、SDK 与 HTTP 调用示例](agent-api.md) 覆盖从上传到导出的连续操作。",
        "",
    ]
    (dst / "agent-inventory.md").write_text("\n".join(lines), encoding="utf8")
    print(
        len(v1["paths"]), "v1 paths", sum(map(len, v1["paths"].values())), "operations"
    )


if __name__ == "__main__":
    main()
