"""Run the bundled WenAI picture and voice workflows against ComfyUI."""

import argparse
import json
import mimetypes
import os
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
IMAGE_WORKFLOWS = {
    "real": ("nsfw-real-v1.0", "85", "value", "77", {".png"}),
    "anime": ("nsfw-anime-v2.0", "17", "string_b", "7", {".png"}),
    "gif": ("nsfw-anime-v3.0", "29", "value", "243", {".gif"}),
    "pony": ("nsfw-anime-v1.0", "74", "string_b", "15", {".png"}),
}
VOICE_WORKFLOW = ("voice-qwen", "2", "text", "3", {".opus", ".ogg", ".flac", ".wav", ".mp3", ".mp4", ".m4a"})


def api(base, endpoint, body=None, content_type=None):
    headers = {"Content-Type": content_type} if content_type else {}
    try:
        with urlopen(Request(base + endpoint, data=body, headers=headers), timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            detail = error.read(8192).decode("utf-8", errors="replace")
        raise RuntimeError(f"{endpoint}: HTTP {error.code} {detail}") from error


def upload_reference(base, reference):
    suffix = reference.suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise ValueError("Reference must be a JPEG, PNG or WebP image")
    name = f"wenai-reference-{uuid4().hex}{suffix}"
    boundary = uuid4().hex
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    header = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; "
        f'filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'
    ).encode("ascii")
    body = header + reference.read_bytes() + f"\r\n--{boundary}--\r\n".encode("ascii")
    uploaded = api(base, "/upload/image", body, f"multipart/form-data; boundary={boundary}")
    return "/".join(part for part in (uploaded.get("subfolder"), uploaded["name"]) if part)


def output_graph(graph, output_node):
    """Keep the selected output and its ancestors (without unused input images)."""
    used = {}
    pending = [output_node]
    while pending:
        node = pending.pop()
        if node in used:
            continue
        used[node] = graph[node]
        for value in graph[node]["inputs"].values():
            if (isinstance(value, list) and len(value) == 2
                    and isinstance(value[0], str) and isinstance(value[1], int)):
                pending.append(value[0])
    return used


def load_graph(workflow, mode, text, motion):
    file, input_node, field, output_node, _ = workflow
    graph = json.loads((ROOT / "workflows" / f"{file}.json").read_text(encoding="utf-8"))
    graph[input_node]["inputs"][field] = text
    if mode == "pony":
        graph["92"]["inputs"]["latent_image"] = ["5", 0]
    elif mode == "anime":
        graph["5"]["inputs"]["latent_image"] = ["4", 0]
    elif mode == "gif":
        graph["25:5"]["inputs"]["latent_image"] = ["25:4", 0]
        graph["241"]["inputs"]["value"] = motion or text
        graph["236:93"]["inputs"]["text"] = ["241", 0]
    graph = output_graph(graph, output_node)
    for node in graph.values():
        if node["class_type"] in {"KSampler", "KSamplerAdvanced"}:
            for field in ("seed", "noise_seed"):
                if isinstance(node["inputs"].get(field), int):
                    node["inputs"][field] = random.randrange(2**32)
    return graph


def await_output(base, prompt_id, node, timeout):
    deadline = time.monotonic() + timeout
    while True:
        item = api(base, "/history/" + quote(prompt_id, safe="")).get(prompt_id)
        if item:
            status = item.get("status", {})
            if status.get("status_str") == "error":
                messages = status.get("messages", [])
                for event, data in messages:
                    if event == "execution_error":
                        raise RuntimeError(data.get("exception_message", "ComfyUI execution failed"))
                raise RuntimeError("ComfyUI execution failed")
            return item.get("outputs", {}).get(node, {})
        if time.monotonic() >= deadline:
            raise TimeoutError("ComfyUI job is still pending")
        time.sleep(1)


def save_outputs(base, outputs, extensions, output_dir, prefix):
    files = []
    for items in outputs.values():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
                continue
            extension = Path(item["filename"]).suffix.lower()
            if extension not in extensions:
                continue
            query = urlencode({
                "filename": item["filename"],
                "subfolder": item.get("subfolder", ""),
                "type": item.get("type", "output"),
            })
            name = f"{prefix}-{len(files) + 1}{extension}"
            temporary = output_dir / f".{name}.part"
            try:
                with urlopen(base + "/view?" + query, timeout=30) as source:
                    with temporary.open("wb") as target:
                        shutil.copyfileobj(source, target)
                if not temporary.stat().st_size:
                    raise RuntimeError("ComfyUI returned an empty media file")
                temporary.replace(output_dir / name)
            finally:
                temporary.unlink(missing_ok=True)
            files.append(name)
    if not files:
        raise RuntimeError("ComfyUI finished without a media file from the expected output node")
    return files


def render(base, mode, text_file, args, prefix):
    result = {"files": []}
    try:
        text = text_file.read_text(encoding="utf-8-sig").strip()
        if not text:
            raise ValueError("Input text is empty")
        motion = (args.motion_file.read_text(encoding="utf-8-sig").strip()
                  if mode == "gif" and args.motion_file else None)
        workflow = VOICE_WORKFLOW if mode == "voice" else IMAGE_WORKFLOWS[mode]
        graph = load_graph(workflow, mode, text, motion)
        output_node, extensions = workflow[3:]
        if mode == "real":
            reference = args.reference or ROOT / "assets" / "face-real.jpg"
            graph["76"]["inputs"]["image"] = upload_reference(base, reference)
        graph[output_node]["inputs"]["filename_prefix"] = "wenai/" + prefix
        queued = api(base, "/prompt", json.dumps({"prompt": graph}).encode("utf-8"), "application/json")
        result["prompt_id"] = queued["prompt_id"]
        outputs = await_output(base, result["prompt_id"], output_node, args.timeout)
        result["files"] = save_outputs(base, outputs, extensions, args.output_dir, prefix)
        result["status"] = "ok"
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        result.update(status="error", error=str(error))
    return result


def endpoint(parser, value):
    url = urlsplit(value)
    if url.scheme not in {"http", "https"} or not url.hostname or url.query or url.fragment:
        parser.error("ComfyUI URL must be an HTTP(S) base address")
    return value.rstrip("/")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-mode", choices=IMAGE_WORKFLOWS, default="real")
    parser.add_argument("--only", choices=("image", "voice"))
    parser.add_argument("--prompt-file", type=Path)
    parser.add_argument("--speech-file", type=Path)
    parser.add_argument("--motion-file", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=780, help="Seconds to wait for each ComfyUI job")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if args.only != "voice" and not args.prompt_file:
        parser.error("--prompt-file is required for image generation")
    if args.only != "image" and not args.speech_file:
        parser.error("--speech-file is required for speech generation")

    base = endpoint(parser, os.environ.get("WENAI_COMFY_URL") or "http://127.0.0.1:8188")
    speech_base = endpoint(parser, os.environ.get("WENAI_TTS_COMFY_URL") or base)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex[:12]
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {}
        if args.only != "voice":
            jobs["image"] = pool.submit(render, base, args.image_mode, args.prompt_file, args, f"wenai-{run_id}-image")
        if args.only != "image":
            jobs["voice"] = pool.submit(render, speech_base, "voice", args.speech_file, args, f"wenai-{run_id}-voice")
        results = {kind: job.result() for kind, job in jobs.items()}
    print(json.dumps(results))
    return 0 if any(result["status"] == "ok" for result in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
