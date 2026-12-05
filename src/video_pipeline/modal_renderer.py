"""Sharded NVIDIA L4 GPU renderer on Modal with Xvfb, Vulkan WebGL, and NVENC."""

from __future__ import annotations

from base64 import b64decode
from bisect import bisect_right
from contextlib import nullcontext
import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

try:
    import modal
except ImportError:  # Allow local imports & unit tests without modal installed.
    modal = None

DEFAULT_SHARDS = 8
VOLUME_NAME = "swayamprep-render-work"
APP_NAME = "swayamprep-l4-renderer"


def compute_shards(total_frames: int, shard_count: int = DEFAULT_SHARDS, *, min_frames_per_shard: int = 1800) -> list[tuple[int, int]]:
    """Partition total_frames into contiguous [start, end) ranges for parallel L4 workers."""
    if total_frames <= 0:
        raise ValueError("total_frames must be positive")
    count = max(1, min(int(shard_count), math.ceil(total_frames / max(1, min_frames_per_shard))))
    base, extra = divmod(total_frames, count)
    shards: list[tuple[int, int]] = []
    cursor = 0
    for idx in range(count):
        span = base + (1 if idx < extra else 0)
        shards.append((cursor, cursor + span))
        cursor += span
    return shards


def title_intro_time(intro_rows: list[dict], frame: int, fps: int = 30) -> tuple[str, float]:
    """Deterministic time lookup matching kinetic_prism_pilot.title_intro_frame."""
    if not intro_rows:
        return "kinetic", frame / fps
    row_index = bisect_right([r["start"] for r in intro_rows], frame) - 1
    row = intro_rows[max(0, row_index)]
    progress = (frame - row["start"]) / max(1, row["length"] - 1)
    keyframes = (0, 0.12, 0.38, 0.60, 0.74, 0.80, 0.91, 1)
    idx = min(row.get("intro_index", row_index), 6)
    return "intro", keyframes[idx] + progress * (keyframes[idx + 1] - keyframes[idx])


def assert_hardware_webgl(renderer_name: str) -> None:
    """Fail fast if Chromium accidentally dropped back to CPU SwiftShader/llvmpipe/lavapipe."""
    text = str(renderer_name or "").strip()
    lower = text.casefold()
    if not text or any(tok in lower for tok in ("swiftshader", "llvmpipe", "softpipe", "lavapipe")):
        raise RuntimeError(f"Expected NVIDIA L4 hardware WebGL, got software renderer: {text or 'none'}")


def _browser_launch_profiles(display: str) -> list[dict]:
    """Ordered hardware GPU Chromium profiles for Linux datacenter L4 nodes."""
    common = [
        "--no-sandbox", "--disable-gpu-sandbox", "--disable-dev-shm-usage",
        "--ignore-gpu-blocklist", "--enable-gpu", "--disable-accelerated-2d-canvas",
        "--hide-scrollbars", "--window-size=1920,1080",
    ]
    return [
        {
            "name": "xvfb-vulkan-2dcpu",
            "headless": False,
            "args": [f"--display={display}", *common, "--use-gl=angle", "--use-angle=vulkan",
                     "--enable-features=Vulkan", "--disable-vulkan-surface"],
        },
        {
            "name": "xvfb-gl-2dcpu",
            "headless": False,
            "args": [f"--display={display}", *common, "--use-gl=angle", "--use-angle=gl"],
        },
        {
            "name": "headless-egl-2dcpu",
            "headless": True,
            "channel": "chromium",
            "args": ["--headless=new", *common, "--use-gl=angle", "--use-angle=gl-egl"],
        },
        {
            "name": "headless-vulkan-2dcpu",
            "headless": True,
            "channel": "chromium",
            "args": ["--headless=new", *common, "--use-gl=angle", "--use-angle=vulkan",
                     "--enable-features=Vulkan", "--disable-vulkan-surface"],
        },
    ]


def _probe_browser_webgl_and_blit(context, three_js: str) -> tuple[str, float, list[str]]:
    """Verify hardware Three.js PBR shaders AND 2D {alpha:false}+reset()+drawImage()."""
    from base64 import b64decode
    from PIL import Image, ImageStat

    probe = context.new_page()
    errors: list[str] = []
    probe.on("pageerror", lambda err: errors.append(f"page:{err}"))
    probe.on("console", lambda msg: errors.append(f"con:{msg.text}") if (
        msg.type == "error" or (msg.type == "warning" and any(
            k in msg.text for k in ("CONTEXT_LOST", "shader error", "INVALID_OPERATION", "WebGL")
        ))
    ) else None)
    try:
        probe.set_content("<canvas id='g' width='1920' height='1080'></canvas><canvas id='m' width='1920' height='1080'></canvas>")
        probe.add_script_tag(content=three_js)
        result = probe.evaluate("""() => {
          const g = document.getElementById('g');
          const m = document.getElementById('m');
          const rendererObj = new THREE.WebGLRenderer({
            canvas: g, alpha: true, antialias: true, preserveDrawingBuffer: true, powerPreference: 'high-performance'
          });
          rendererObj.setSize(1920, 1080, false);
          rendererObj.setPixelRatio(1);
          rendererObj.toneMapping = THREE.ACESFilmicToneMapping;
          const gl = rendererObj.getContext();
          const ext = gl.getExtension('WEBGL_debug_renderer_info');
          const renderer = ext ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) || '') : String(gl.getParameter(gl.RENDERER) || '');
          const scene = new THREE.Scene();
          const camera = new THREE.PerspectiveCamera(35, 16 / 9, 0.1, 100);
          camera.position.set(0, 0, 5);
          scene.add(new THREE.AmbientLight(0xffffff, 0.9));
          const dir = new THREE.DirectionalLight(0xfff7e6, 1.5);
          dir.position.set(3, 4, 5);
          scene.add(dir);
          const mesh = new THREE.Mesh(
            new THREE.BoxGeometry(2.2, 2.2, 2.2),
            new THREE.MeshStandardMaterial({color: 0xF3BE37, metalness: 0.7, roughness: 0.25})
          );
          mesh.rotation.set(0.4, 0.6, 0);
          scene.add(mesh);
          rendererObj.render(scene, camera);
          const lost = gl.isContextLost();
          const ctx = m.getContext('2d', {alpha: false});
          if (typeof ctx.reset === 'function') ctx.reset();
          ctx.fillStyle = '#07090f';
          ctx.fillRect(0, 0, 1920, 1080);
          ctx.drawImage(g, 0, 0, 1920, 1080);
          rendererObj.dispose();
          return {renderer, lost, b64: m.toDataURL('image/jpeg', 0.94).split(',')[1] || ''};
        }""")
        if result.get("lost"):
            errors.append("gl.isContextLost() == true")
        renderer = str(result.get("renderer") or "")
        b64 = str(result.get("b64") or "")
        stddev = 0.0
        if b64:
            bmp = Image.open(io.BytesIO(b64decode(b64)))
            stddev = float(max(ImageStat.Stat(bmp).stddev))
        return renderer, stddev, errors
    finally:
        probe.close()


def preview_check_frames(timeline: dict, intro_length: int) -> dict[str, int]:
    """Select key representative frame indices covering intro, quiz, timer, reveal, and teach."""
    fps = timeline["fps"]
    question_rows = [row for row in timeline["scenes"] if row["kind"] == "question"]
    wait_row = next(row for row in timeline["scenes"] if row["kind"] == "wait")
    reveal_row = next(row for row in timeline["scenes"] if row["kind"] == "reveal")
    explanation_row = next(row for row in timeline["scenes"] if row["kind"] == "explanation")
    mid_idx = min(9, len(question_rows) - 1)
    return {
        "intro_logo": max(0, intro_length - 10),
        "question_01": question_rows[0]["start"] + 3 * fps,
        "question_10": question_rows[mid_idx]["start"] + 3 * fps,
        "question_20": question_rows[-1]["start"] + 3 * fps,
        "timer": wait_row["start"] + fps,
        "reveal": reveal_row["start"] + fps,
        "explanation": explanation_row["start"] + 2 * fps,
    }


def _probe_frame_count(mp4_path: Path) -> int:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "default=noprint_wrappers=1:nokey=1", str(mp4_path)],
        text=True, timeout=60,
    ).strip()
    return int(out.splitlines()[0].strip().rstrip(","))


def _nvenc_command(fps: int, shard_frames: int, output_mp4: Path) -> list[str]:
    return [
        "ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
        "-vcodec", "mjpeg", "-i", "pipe:0", "-frames:v", str(shard_frames),
        "-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0",
        "-pix_fmt", "yuv420p", "-r", str(fps), "-fps_mode", "cfr", str(output_mp4),
    ]


def _render_shard_impl(run_key: str, shard_index: int, start_frame: int, end_frame: int) -> dict:
    from PIL import Image, ImageStat
    from playwright.sync_api import sync_playwright

    work_dir = Path("/work") / run_key
    bundle = json.loads((work_dir / "bundle.json").read_text(encoding="utf-8"))
    timeline = bundle["timeline"]
    fps = int(timeline["fps"])
    intro_rows = [row for row in timeline["scenes"] if row["kind"] == "intro"]
    intro_length = max((row["start"] + row["length"] for row in intro_rows), default=0)
    shard_frames = end_frame - start_frame

    chunks_dir = work_dir / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    remote_chunk = chunks_dir / f"chunk_{shard_index:03d}.mp4"
    meta_dir = work_dir / "meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    if remote_chunk.is_file() and (shard_index > 0 or (meta_dir / "thumbnail.jpg").is_file()):
        try:
            if _probe_frame_count(remote_chunk) == shard_frames:
                return {"shard": shard_index, "frames": shard_frames, "seconds": 0.0, "cached": True}
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    display_num = 99 + shard_index
    display = f":{display_num}"
    os.environ["DISPLAY"] = display
    xvfb = subprocess.Popen(["Xvfb", display, "-screen", "0", "1920x1080x24", "-ac"])
    started = time.monotonic()
    local_chunk = Path(f"/tmp/chunk_{shard_index:03d}.mp4")
    socket_path = Path(f"/tmp/.X11-unix/X{display_num}")
    for _ in range(50):
        if socket_path.exists():
            break
        if xvfb.poll() is not None:
            raise RuntimeError(f"Xvfb exited early on display {display} with code {xvfb.returncode}")
        time.sleep(0.1)

    try:
        subprocess.run(["nvidia-smi"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with sync_playwright() as playwright:
            attempts: list[str] = []
            browser = None
            context = None
            gl_renderer = ""
            active_profile = ""
            for profile in _browser_launch_profiles(display):
                launch_kwargs = {"headless": profile["headless"], "args": profile["args"]}
                if profile.get("channel"):
                    launch_kwargs["channel"] = profile["channel"]
                cand_browser = None
                cand_context = None
                try:
                    cand_browser = playwright.chromium.launch(**launch_kwargs)
                    cand_context = cand_browser.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
                    cand_context.route("https://**/*", lambda route: route.abort())
                    cand_context.route("http://**/*", lambda route: route.abort())
                    cand_renderer, blit_stddev, probe_errs = _probe_browser_webgl_and_blit(cand_context, bundle["three_js"])
                    assert_hardware_webgl(cand_renderer)
                    if probe_errs:
                        raise RuntimeError(f"Three.js PBR shader/context failed (renderer={cand_renderer!r}, errors={probe_errs[:4]})")
                    if blit_stddev < 10:
                        raise RuntimeError(f"WebGL 2D blit produced blank canvas (stddev={blit_stddev:.2f}, errors={probe_errs[:4]})")
                    browser = cand_browser
                    context = cand_context
                    gl_renderer = cand_renderer
                    active_profile = profile["name"]
                    print(f"[shard {shard_index}] GPU browser ready: profile={active_profile} renderer={gl_renderer!r} blit_stddev={blit_stddev:.1f}", flush=True)
                    break
                except Exception as exc:
                    attempts.append(f"{profile['name']}: {exc}")
                    if cand_context is not None:
                        cand_context.close()
                    if cand_browser is not None:
                        cand_browser.close()
            if browser is None or context is None:
                icd_dirs = [str(p) for p in Path("/etc/vulkan/icd.d").glob("*")] + [str(p) for p in Path("/usr/share/vulkan/icd.d").glob("*")]
                raise RuntimeError(f"No working NVIDIA GPU Chromium profile ({'; '.join(attempts)}; vulkan_icds={icd_dirs})")
            try:
                page_errors: list[str] = []
                intro_page = None
                if start_frame < intro_length or shard_index == 0:
                    intro_page = context.new_page()
                    intro_page.on("pageerror", lambda err: page_errors.append(f"intro:{err}"))
                    intro_page.on("console", lambda msg: page_errors.append(f"intro_con:{msg.text}") if msg.type in ("error", "warning") else None)
                    intro_page.set_content(bundle["page"])
                    intro_page.add_script_tag(content=bundle["three_js"])
                    intro_page.add_script_tag(content=bundle["intro_js"])
                    intro_page.evaluate("""() => {
                      let n = 51731; const random = Math.random;
                      Math.random = () => ((n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296);
                      try { window.videoInit(); } finally { Math.random = random; }
                    }""")
                    intro_page.evaluate("() => window.__logoReady")

                video_page = None
                if end_frame > intro_length or shard_index == 0:
                    video_page = context.new_page()
                    video_page.on("pageerror", lambda err: page_errors.append(f"video:{err}"))
                    video_page.on("console", lambda msg: page_errors.append(f"video_con:{msg.text}") if msg.type in ("error", "warning") else None)
                    video_page.set_content(bundle["page"])
                    video_page.add_script_tag(content=bundle["three_js"])
                    video_page.add_script_tag(content=bundle["kinetic_js"])
                    payload = {"mcqs": bundle["mcqs"], "rows": timeline["scenes"], "frames": timeline["frames"]}
                    video_page.evaluate("""payload => {
                      let n = 51731; const random = Math.random;
                      Math.random = () => ((n = (Math.imul(n, 1664525) + 1013904223) >>> 0) / 4294967296);
                      try { window.videoInit(payload); } finally { Math.random = random; }
                    }""", payload)
                    video_page.evaluate("() => window.__logoReady")

                def capture(page, moments: list[float]) -> list[bytes]:
                    return [b64decode(val) for val in page.evaluate(
                        "times => times.map(t => { window.videoDraw(t); return document.querySelector('canvas').toDataURL('image/jpeg', .94).split(',')[1]; })",
                        moments,
                    )]

                if shard_index == 0:
                    for name, frame in preview_check_frames(timeline, intro_length).items():
                        if frame < intro_length:
                            _, moment = title_intro_time(intro_rows, frame, fps)
                            raw = capture(intro_page, [moment])[0]
                        else:
                            raw = capture(video_page, [frame / fps])[0]
                        bmp = Image.open(io.BytesIO(raw))
                        max_std = max(ImageStat.Stat(bmp).stddev)
                        if bmp.size != (1920, 1080) or max_std < 10:
                            raise RuntimeError(
                                f"Blank or malformed {name} preview frame "
                                f"(profile={active_profile}, renderer={gl_renderer!r}, size={bmp.size}, "
                                f"stddev={max_std:.2f}, errors={page_errors[:5]})"
                            )
                        bmp.save(meta_dir / f"preview_{name}.jpg", quality=92)

                    thumb_ctx = browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
                    try:
                        def handle_https(route):
                            if "three.min.js" in route.request.url:
                                route.fulfill(status=200, content_type="application/javascript", body=bundle["three_js"])
                            else:
                                route.abort()

                        thumb_ctx.route("https://**/*", handle_https)
                        thumb_ctx.route("http://**/*", lambda route: route.abort())
                        tpage = thumb_ctx.new_page()
                        errors: list[str] = []
                        tpage.on("pageerror", lambda err: errors.append(str(err)))
                        tpage.set_content(bundle["thumbnail_html"])
                        tpage.evaluate("() => window.__logoReady")
                        meta = tpage.evaluate("payload => window.setThumbnailPayload(payload)", bundle["thumbnail_payload"])
                        tpage.wait_for_timeout(120)
                        thumb_url = tpage.evaluate("() => document.getElementById('masterCanvas').toDataURL('image/jpeg', 0.94)")
                        if errors:
                            raise RuntimeError(f"Thumbnail renderer failed with JS errors: {'; '.join(errors)}")
                        if not meta or meta.get("count", 0) < min(3, len(bundle["thumbnail_payload"]["mcqs"])):
                            raise RuntimeError("Dynamic thumbnail failed to embed episode questions")
                        tbmp = Image.open(io.BytesIO(b64decode(thumb_url.split(",", 1)[1])))
                        if tbmp.size != (1280, 720) or max(ImageStat.Stat(tbmp).stddev) < 10:
                            raise RuntimeError("Blank or malformed dynamic thumbnail frame")
                        tbmp.save(meta_dir / "thumbnail.jpg", quality=92)
                    finally:
                        thumb_ctx.close()

                cmd = _nvenc_command(fps, shard_frames, local_chunk)
                with subprocess.Popen(cmd, stdin=subprocess.PIPE) as ffmpeg:
                    try:
                        chunk_size = 48
                        for offset in range(start_frame, end_frame, chunk_size):
                            batch = list(range(offset, min(offset + chunk_size, end_frame)))
                            captures: dict[int, bytes] = {}
                            intro_frames = [f for f in batch if f < intro_length]
                            quiz_frames = [f for f in batch if f >= intro_length]
                            if intro_frames:
                                captures.update(zip(intro_frames, capture(
                                    intro_page, [title_intro_time(intro_rows, f, fps)[1] for f in intro_frames])))
                            if quiz_frames:
                                captures.update(zip(quiz_frames, capture(
                                    video_page, [f / fps for f in quiz_frames])))
                            for f in batch:
                                ffmpeg.stdin.write(captures[f])
                    finally:
                        if ffmpeg.stdin:
                            ffmpeg.stdin.close()
                    if ffmpeg.wait() != 0:
                        raise RuntimeError(f"FFmpeg NVENC failed on shard {shard_index}")
                if _probe_frame_count(local_chunk) != shard_frames:
                    raise RuntimeError(f"Shard {shard_index} frame count mismatch")
                shutil.copyfile(local_chunk, remote_chunk)
            finally:
                browser.close()
    finally:
        xvfb.terminate()
        xvfb.wait(timeout=10)
    return {"shard": shard_index, "frames": shard_frames, "seconds": round(time.monotonic() - started, 2),
            "renderer": gl_renderer, "cached": False}


if modal is not None:
    GPU_IMAGE = (
        modal.Image.debian_slim(python_version="3.11")
        .apt_install(
            "xvfb", "ffmpeg", "libvulkan1", "libgl1", "libegl1", "libgles2",
            "mesa-vulkan-drivers", "vulkan-tools",
            "fonts-noto-core", "fonts-noto-extra",
            "libnss3", "libnspr4", "libatk1.0-0", "libatk-bridge2.0-0",
            "libcups2", "libdrm2", "libdbus-1-3", "libxkbcommon0",
            "libxcomposite1", "libxdamage1", "libxfixes3", "libxrandr2",
            "libgbm1", "libasound2", "libpango-1.0-0", "libatspi2.0-0", "libgtk-3-0",
        )
        .pip_install("playwright==1.65.2", "Pillow==13.0.0")
        .run_commands("playwright install chromium", "playwright install-deps chromium")
    )
    CPU_IMAGE = modal.Image.debian_slim(python_version="3.11").apt_install("ffmpeg")
    app = modal.App(APP_NAME)
    VOLUME = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

    @app.function(image=GPU_IMAGE, gpu="L4", timeout=1200, retries=1, volumes={"/work": VOLUME})
    def render_shard(run_key: str, shard_index: int, start_frame: int, end_frame: int) -> dict:
        VOLUME.reload()
        result = _render_shard_impl(run_key, shard_index, start_frame, end_frame)
        VOLUME.commit()
        return result

    @app.function(image=CPU_IMAGE, cpu=2, timeout=600, volumes={"/work": VOLUME})
    def assemble_shards(run_key: str, shard_count: int, expected_frames: int) -> dict:
        VOLUME.reload()
        work_dir = Path("/work") / run_key
        concat_file = Path(f"/tmp/concat_{run_key}.txt")
        lines = [f"file '{(work_dir / 'chunks' / f'chunk_{idx:03d}.mp4').as_posix()}'" for idx in range(shard_count)]
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out_mp4 = work_dir / "video_only.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", str(concat_file), "-c", "copy", str(out_mp4)],
            check=True,
        )
        if _probe_frame_count(out_mp4) != expected_frames:
            raise RuntimeError("Assembled Modal MP4 frame count does not match expected frames")
        VOLUME.commit()
        return {"bytes": out_mp4.stat().st_size, "frames": expected_frames}


def render_via_modal(
    *,
    output_dir: Path,
    run_key: str,
    bundle: dict,
    voice: Path,
    music: Path,
    audio_filter: str,
    result_mp4: Path,
    shards: int | None = None,
) -> tuple[Path, float]:
    """Dispatch frame rendering to parallel Modal L4 GPUs and mux final audio locally."""
    from .content import Blocked, dump
    from .providers import log

    if modal is None:
        raise Blocked("Modal SDK is not installed in this environment")
    if not os.getenv("MODAL_TOKEN_ID") or not os.getenv("MODAL_TOKEN_SECRET"):
        if not (Path.home() / ".modal.toml").is_file():
            raise Blocked("Missing MODAL_TOKEN_ID / MODAL_TOKEN_SECRET for Modal L4 GPU rendering")

    timeline = bundle["timeline"]
    total_frames = int(timeline["frames"])
    shard_count = int(shards or os.getenv("VIDEO_MODAL_SHARDS") or DEFAULT_SHARDS)
    ranges = compute_shards(total_frames, shard_count)
    started = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="swayamprep-modal-in-") as scratch:
        bundle_path = Path(scratch) / "bundle.json"
        dump(bundle_path, bundle)
        with VOLUME.batch_upload(force=True) as batch:
            batch.put_file(str(bundle_path), f"/{run_key}/bundle.json")

    log("modal_l4_render_started", run_key=run_key, shards=len(ranges), frames=total_frames)
    video_only = output_dir / f".{result_mp4.stem}-modal-video.mp4"
    temporary = result_mp4.with_name(f".{result_mp4.stem}-{os.getpid()}.mp4")
    try:
        output_ctx = modal.enable_output() if hasattr(modal, "enable_output") else nullcontext()
        with output_ctx:
            with app.run():
                shard_results = list(render_shard.starmap(
                    [(run_key, idx, s, e) for idx, (s, e) in enumerate(ranges)]
                ))
                log("modal_l4_shards_complete", run_key=run_key, shards=shard_results)
                assembled = assemble_shards.remote(run_key, len(ranges), total_frames)
                log("modal_l4_video_assembled", run_key=run_key, **assembled)

        with video_only.open("wb") as handle:
            for chunk in VOLUME.read_file(f"/{run_key}/video_only.mp4"):
                handle.write(chunk)
        for name in ("thumbnail.jpg", *(f"preview_{k}.jpg" for k in preview_check_frames(timeline, max(
                (r["start"] + r["length"] for r in timeline["scenes"] if r["kind"] == "intro"), default=0)))):
            target = output_dir / name
            with target.open("wb") as handle:
                for chunk in VOLUME.read_file(f"/{run_key}/meta/{name}"):
                    handle.write(chunk)

        command = [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(video_only),
            "-i", str(voice), "-stream_loop", "-1", "-i", str(music),
            "-filter_complex", audio_filter, "-map", "0:v:0", "-map", "[aout]",
            "-frames:v", str(total_frames), "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(temporary),
        ]
        subprocess.run(command, check=True)
        temporary.replace(result_mp4)
    finally:
        if video_only.is_file():
            video_only.unlink(missing_ok=True)
        try:
            VOLUME.remove_file(f"/{run_key}", recursive=True)
        except Exception:
            pass

    return result_mp4, time.monotonic() - started
