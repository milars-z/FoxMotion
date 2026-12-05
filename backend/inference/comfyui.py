import asyncio
import json
import shutil
import subprocess
import time
from collections import defaultdict
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from backend.models.jobs import (
    FAMILY,
    KINDS,
    MODES,
    Capability,
    Request,
    validate_request,
)
from backend.game.video import copy_silent, disconnect_audio
from backend.models.registry import DEFAULT_PROFILE, manifest_path
from backend.services import privacy
from backend.services.files import inside, validate_media

from . import private_comfy
from .base import Canceled, InferenceBackend, InferenceError, LostExecution
from .workflow import WorkflowAdapter, demand, safe_relative


def normalize_reference(source, dest, video, resolution):
    width, height = map(int, resolution.split("x"))
    command = ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe",
               "-threads", "2", "-i", str(source), "-t", "15"]
    if video:
        # Limit decoded input size and normalize the 24 fps time base expected by H3.
        scale = f"scale=w='min(iw,{width})':h='min(ih,{height})':force_original_aspect_ratio=decrease:force_divisible_by=2"
        command += ["-map","0:v:0","-an","-vf","fps=24,"+scale,"-c:v","libx264","-threads","2","-pix_fmt","yuv420p"]
    else:
        command += ["-map","0:a:0","-vn","-ar","32000","-ac","2","-c:a","pcm_s16le"]
    try:
        subprocess.run([*command,"-map_metadata","-1","-map_chapters","-1",str(dest)],check=True,capture_output=True,timeout=180)
        if video:
            count = subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0",
                    "-show_entries","stream=nb_frames","-of","csv=p=0",str(dest)], text=True, stderr=subprocess.PIPE)
            if int(count.strip()) < 5:
                raise InferenceError("参考视频至少需要 5 帧（24 fps）")
    except (subprocess.SubprocessError, ValueError) as exc:
        raise InferenceError("参考素材无法转换为 H3 支持的格式") from exc


class ComfyUIBackend(InferenceBackend):
    def __init__(self, settings, transport=None, websocket=connect):
        self.cfg, self.transport, self.websocket = settings, transport, websocket
        self._objects = None
        self._expires = 0.0

    def client(self):
        return httpx.AsyncClient(
            base_url=self.cfg.comfyui_url,
            transport=self.transport,
            trust_env=False,
            timeout=10,
            follow_redirects=False,
        )

    @staticmethod
    async def get(client, path):
        result = await client.get(path)
        result.raise_for_status()
        return result.json()

    async def object_info(self):
        if self._objects is None or time.monotonic() >= self._expires:
            async with self.client() as client:
                self._objects = await self.get(client, "/object_info")
            self._expires = time.monotonic() + 2
        return self._objects

    async def capabilities(self):
        return [await self.selection_cap(mode) for mode in MODES]

    async def selection_cap(self, mode, profile_id=DEFAULT_PROFILE, lora_id=None):
        path = manifest_path(self.cfg, mode, profile_id, lora_id)
        try:
            if not path.is_file():
                raise InferenceError(
                    "NOT_CONFIGURED / WORKFLOW_NOT_CONFIGURED · 缺少此组合的 API 工作流"
                )
            if not shutil.which("ffprobe"):
                raise InferenceError("缺少 ffprobe")
            objects = await self.object_info()
            adapter = await asyncio.to_thread(
                WorkflowAdapter, self.cfg, mode, objects, profile_id, lora_id
            )
            return adapter.cap
        except (httpx.HTTPError, ValueError):
            reason = "UNVERIFIED · 无法读取本机 ComfyUI 节点清单"
        except InferenceError as err:
            reason = str(err)
        return Capability(mode=mode, family=FAMILY[mode], ready=False, reason=reason)

    @staticmethod
    def queues(state):
        return {
            name: [row[1] for row in state[name]]
            for name in ("queue_running", "queue_pending")
        }

    async def safe_to_clean(self, prompt_id):
        try:
            async with self.client() as client:
                q = self.queues(await self.get(client, "/queue"))
                return all(
                    prompt_id not in ids if prompt_id else not ids for ids in q.values()
                )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
            return False

    async def clean_private(self, journal):
        async with self.client() as client:
            return await private_comfy.clean(client, journal)

    async def inputs(self, client, run, files, reference_size=None):
        names = defaultdict(list)
        sub = run.comfy_subfolder
        root = inside(self.cfg.comfy_dir("input"), sub)
        root.mkdir(parents=True, exist_ok=True)
        for f in files:
            run.check()
            path = inside(run.inputs, f["name"])
            name = path.name
            if run.private_path and KINDS[f["role"]] == "image":
                name = path.stem + ".png"
                await asyncio.to_thread(private_comfy.clean_image, path, inside(root, name))
            elif KINDS[f["role"]] == "image":
                with path.open("rb") as stream:
                    res = await client.post(
                        "/upload/image",
                        files={"image": (name, stream, f["mime"])},
                        data={"type": "input", "subfolder": sub, "overwrite": "false"},
                    )
                res.raise_for_status()
                info = res.json()
                demand(
                    info.get("type") == "input"
                    and info.get("subfolder", "").replace("\\", "/") == sub
                    and info.get("name") == name,
                    "ComfyUI 图片上传位置不匹配",
                )
            elif reference_size and f["role"] in ("ref_video", "ref_audio"):
                is_video = f["role"] == "ref_video"
                name = path.stem + ("-24fps.mp4" if is_video else "-32khz.wav")
                await asyncio.to_thread(normalize_reference, path, inside(root, name), is_video, reference_size)
            else:
                await asyncio.to_thread(shutil.copyfile, path, inside(root, name))
            names[f["role"]].append(sub + "/" + name)
        return names

    async def save_result(self, run, v, history):
        outputs = (
            history.get("outputs", {}).get(v.output_node, {}).get(v.output_key, [])
        )
        candidates = [
            f
            for f in outputs
            if isinstance(f, dict)
            and f.get("type") == "output"
            and Path(f.get("filename", "")).suffix.lower() in (".mp4", ".webm")
        ]
        demand(len(candidates) == 1, "工作流必须输出一个可播放的 MP4 或 WebM")
        f = candidates[0]
        sub = f["subfolder"].replace("\\", "/")
        demand(
            sub == run.comfy_subfolder
            and safe_relative(f["filename"])
            and "/" not in f["filename"],
            "拒绝读取任务专属目录以外的输出",
        )
        src = inside(self.cfg.comfy_dir("output"), sub, f["filename"])
        dest = run.outputs / f"{uuid4()}{src.suffix.lower()}"
        demand(src.is_file(), "ComfyUI 结果文件不存在")
        copier = private_comfy.copy_video if run.private_path else shutil.copyfile
        if not run.private_path:
            with run.store.connection() as db:
                if db.execute('SELECT 1 FROM game_assets WHERE job_id=? LIMIT 1', (run.id,)).fetchone():
                    copier = copy_silent
        await asyncio.to_thread(copier, src, dest)
        await asyncio.to_thread(validate_media, dest, "video")
        return dest

    async def monitor(self, run, client, ws, pid, v, deadline, revoked=None):
        next_queue = 0
        node_stage = "本机节点执行中"
        while time.monotonic() < deadline:
            rec = (await self.get(client, "/history/" + pid)).get(pid)
            if rec:
                status = rec.get("status", {})
                if not run.private_path and (status.get("completed") or status.get("status_str")=="error"):
                    from backend.game.production import record_engine
                    with run.store.connection(True) as db:
                        record_engine(db,run.id,status.get("messages",[]))
                if revoked is not None and v.loader:
                    loader_nodes = {m.node for m in v.models if m.folder == "loras"}
                    diagnostics = [
                        entry[1].get("exception_message", "")
                        for entry in status.get("messages", [])
                        if isinstance(entry, list)
                        and len(entry) == 2
                        and isinstance(entry[1], dict)
                        and str(entry[1].get("node_id")) in loader_nodes
                    ]
                    if any(
                        token in str(msg).lower()
                        for msg in diagnostics
                        for token in (
                            "unmatched key",
                            "lora key not loaded",
                            "size mismatch",
                            "shape mismatch",
                        )
                    ):
                        revoked.touch()
                        run.check()
                        raise InferenceError(
                            "LORA_KEYS_INCOMPATIBLE · 本机 loader 报告键或形状不匹配"
                        )
                if status.get("status_str") == "error":
                    run.check()
                    raise InferenceError(
                        "ComfyUI 工作流执行失败，请检查本机 ComfyUI 服务日志"
                    )
                if status.get("completed"):
                    run.check()
                    run.stage("保存视频输出")
                    return await self.save_result(run, v, rec)
            if time.monotonic() >= next_queue:
                q = self.queues(await self.get(client, "/queue"))
                if run.canceled():
                    if pid in q["queue_pending"]:
                        (
                            await client.post("/queue", json={"delete": [pid]})
                        ).raise_for_status()
                    elif pid in q["queue_running"]:
                        # Newer local servers provide a targeted cancellation route.
                        # Older servers finish this prompt and we discard its result.
                        reply = await client.post(
                            "/api/jobs/" + pid + "/cancel", json={}
                        )
                        if reply.status_code not in (404, 405):
                            reply.raise_for_status()
                    if not any(pid in ids for ids in q.values()):
                        raise Canceled()
                    run.stage("正在取消，等待本机释放执行资源")
                else:
                    run.stage(
                        node_stage
                        if pid in q["queue_running"]
                        else "等待本机输出"
                    )
                next_queue = time.monotonic() + 1.5
            if ws is None:
                await asyncio.sleep(0.6)
                continue
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=0.65)
                if isinstance(msg, str):
                    event = json.loads(msg)
                    if (
                        event.get("data", {}).get("prompt_id") == pid
                        and not run.canceled()
                        and event.get("type")
                        in ("executing", "progress", "execution_start")
                    ):
                        update = event.get("data", {})
                        if (
                            event["type"] == "progress"
                            and isinstance(update.get("max"), int)
                            and isinstance(update.get("value"), int)
                        ):
                            node_stage = f"推理进度 {update['value']} / {update['max']}"
                        else:
                            node_stage = "本机节点执行中"
                        run.stage(node_stage)
                # Throttle history reads even if the server streams many node events.
                await asyncio.sleep(0.2)
            except TimeoutError:
                pass
            except (WebSocketException, OSError, ValueError):
                ws = None
        raise LostExecution("等待 ComfyUI 超时，请核对本机队列后重新生成")

    async def generate(self, run):
        deadline = time.monotonic() + self.cfg.comfy_timeout_seconds
        client_id = str(uuid4())
        submitted = False
        async with self.client() as client:
            ws = None
            try:
                files = json.loads(run.job["input_files_json"])
                req = Request(
                    mode=run.job["mode"],
                    prompt=run.job["prompt"],
                    parameters=json.loads(run.job["parameters_json"]),
                    roles=[f["role"] for f in files],
                )
                p = req.parameters
                if run.private_path:
                    flags = (await self.get(client, "/system_stats"))["system"].get("argv", [])
                    if "--cache-classic" not in flags or "--enable-assets" in flags:
                        raise InferenceError("保密执行需要 classic 缓存并关闭资产索引")
                    for kind in ("input", "output"):
                        privacy.local_dir(privacy.staging(self.cfg, kind, run.staging_key))
                adapter = await asyncio.to_thread(
                    WorkflowAdapter,
                    self.cfg,
                    req.mode,
                    await self.get(client, "/object_info"),
                    p.model_profile_id,
                    p.active_lora,
                )
                validate_request(req, adapter.cap)
                saved = run.job.get("comfy_prompt_id")
                if saved:
                    record = (await self.get(client,"/history/"+saved)).get(saved)
                    queues = self.queues(await self.get(client,"/queue"))
                    if not record and not any(saved in ids for ids in queues.values()):
                        raise LostExecution("上次推理在 ComfyUI 队列和历史中均不存在")
                    from collections import Counter
                    variant=next(v for counts,v,_ in adapter.graphs if v.reference_node or counts==dict(Counter(req.roles)))
                    submitted=True
                    return await self.monitor(run,client,None,saved,variant,deadline,adapter.revocation_paths.get(variant.workflow))
                run.stage("等待本机队列空闲")
                while any(self.queues(await self.get(client, "/queue")).values()):
                    run.check()
                    if time.monotonic() >= deadline:
                        raise InferenceError("等待本机队列超时")
                    await asyncio.sleep(1)
                dynamic_ref = any(v.reference_node for _, v, _ in adapter.graphs)
                if dynamic_ref:
                    names = await self.inputs(client, run, files, req.parameters.resolution)
                else:
                    names = await self.inputs(client, run, files)
                bound = req.model_copy(update={"prompt":"private caption"}) if run.private_path else req
                graph, v = adapter.render(bound, names, f"{run.comfy_subfolder}/{uuid4()}")
                body = {"client_id": client_id, "prompt": graph}
                if not run.private_path:
                    with run.store.connection(True) as db:
                        if db.execute('SELECT 1 FROM game_assets WHERE job_id=? LIMIT 1', (run.id,)).fetchone():
                            disconnect_audio(graph)
                        db.execute("""UPDATE game_assets SET context=json_set(context,
                            '$.workflow_snapshot',json(?)) WHERE job_id=?""",(json.dumps(graph),run.id))
                if run.private_path:
                    private_comfy.protect_graph(graph, v, privacy.staging(self.cfg, "input", run.staging_key), req.prompt)
                    generation_id = str(uuid4())
                    journal = {"generation":generation_id, "scrub":str(uuid4()),
                               "graph":private_comfy.maintenance_graph(graph)}
                    body.update(prompt_id=generation_id, extra_data={"preview_method":"none"})
                if not run.private_path:
                    with suppress(OSError, WebSocketException, TimeoutError):
                        ws = await self.websocket(
                            self.cfg.comfyui_url.replace("http://", "ws://", 1) + "/ws?clientId=" + client_id,
                            open_timeout=3, close_timeout=1, proxy=None,
                        )
                run.check()
                if run.private_path:
                    privacy.write_json(run.private_path / "comfy.json", journal)
                if not run.private_path:
                    with run.store.connection() as db:
                        agent_job=db.execute("SELECT 1 FROM agent_items WHERE job_id=?",(run.id,)).fetchone()
                    if agent_job:
                        body["prompt_id"]=str(uuid4())
                        run.remote(body["prompt_id"])
                submitted = True
                res = await client.post("/prompt", json=body)
                if res.status_code == 400:
                    if run.private_path:
                        (run.private_path / "comfy.json").unlink(missing_ok=True)
                    raise InferenceError("ComfyUI 拒绝工作流，请检查节点和输入绑定")
                res.raise_for_status()
                pid = res.json()["prompt_id"]
                if not isinstance(pid, str) or not safe_relative(pid) or "/" in pid:
                    raise LostExecution("ComfyUI 返回了无效任务 ID，请核对本机队列")
                if run.private_path and pid != generation_id:
                    raise LostExecution("保密任务编号未确认")
                run.remote(pid)
                return await self.monitor(
                    run,
                    client,
                    ws,
                    pid,
                    v,
                    deadline,
                    adapter.revocation_paths.get(v.workflow),
                )
            except (httpx.HTTPError, KeyError, ValueError, OSError, TypeError) as err:
                if submitted:
                    raise LostExecution(
                        "无法确认 ComfyUI 执行结果，请检查本机队列与输出目录"
                    ) from err
                raise InferenceError("本机 ComfyUI 请求或文件校验失败") from err
            finally:
                if ws is not None:
                    with suppress(OSError, WebSocketException):
                        await ws.close()
