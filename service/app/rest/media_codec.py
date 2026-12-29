"""一次性图片解码进程。仅接收服务端验证过的配置和受限的 stdin 图片，输出重新编码的 WebP。"""

from io import BytesIO
import json
import sys
from types import SimpleNamespace
import warnings

INVALID = 2
TOO_LARGE = 3


def _limits(cfg: SimpleNamespace) -> None:
    if sys.platform.startswith("linux"):
        import resource

        # 保留宿主已施加的更低限制。
        for name, budget in ((resource.RLIMIT_AS, cfg.decode_memory_mib * 1024 * 1024),
                             (resource.RLIMIT_CPU, cfg.decode_cpu_seconds)):
            soft, hard = resource.getrlimit(name)
            limit = min(x for x in (budget, soft, hard) if x >= 0)
            resource.setrlimit(name, (limit, limit))


def _convert(raw: bytes, kind: str, cfg: SimpleNamespace) -> bytes:
    # 仅子进程加载 Pillow，图片插件的设置不影响服务进程。
    from PIL import Image, ImageFile, ImageOps, PngImagePlugin

    Image.MAX_IMAGE_PIXELS = min(cfg.max_side ** 2, cfg.max_total_pixels)
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    PngImagePlugin.MAX_TEXT_CHUNK = cfg.png_text_bytes
    PngImagePlugin.MAX_TEXT_MEMORY = cfg.png_text_bytes
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    allowed = ("JPEG", "PNG", "WEBP") if kind == "avatar" else ("JPEG", "PNG", "WEBP", "GIF")
    frames, durations = [], []
    pixels = elapsed = 0
    try:
        with Image.open(BytesIO(raw), formats=allowed) as src:
            if max(src.size) > cfg.max_side:
                raise SystemExit(TOO_LARGE)
            animated = getattr(src, "is_animated", False)
            if animated and (kind != "emote" or src.format not in ("WEBP", "GIF")):
                raise SystemExit(INVALID)
            if not animated and src.format != "GIF" and len(raw) > cfg.static_bytes:
                raise SystemExit(TOO_LARGE)
            src.verify()
        with Image.open(BytesIO(raw), formats=allowed) as src:
            # 不读取 GIF.n_frames。它可能先遍历全部帧，绕过预期的工作量上限。
            for index in range(cfg.max_frames + 1):
                try:
                    src.seek(index)
                except EOFError:
                    break
                pixels += src.width * src.height
                if index >= cfg.max_frames or pixels > cfg.max_total_pixels or max(src.size) > cfg.max_side:
                    raise SystemExit(TOO_LARGE)
                src.load()
                duration = max(cfg.min_frame_ms, int(src.info.get("duration", 0)))
                elapsed += duration
                if animated and elapsed > cfg.max_duration_ms:
                    raise SystemExit(TOO_LARGE)
                # 动图逐帧合成为完整画布，只复制像素，不传 EXIF、ICC、注释和尾随内容。
                oriented = ImageOps.exif_transpose(src).convert("RGBA")
                image = Image.new("RGBA", oriented.size)
                image.paste(oriented)
                if kind == "avatar":
                    image = ImageOps.fit(image, (cfg.avatar_side, cfg.avatar_side), method=Image.Resampling.LANCZOS)
                else:
                    image.thumbnail((cfg.emote_side, cfg.emote_side), Image.Resampling.LANCZOS)
                if frames and (not animated or image.size != frames[0].size):
                    raise SystemExit(INVALID)
                frames.append(image)
                durations.append(duration)
                if not animated:
                    break
        if not frames or (animated and len(frames) < 2):
            raise SystemExit(INVALID)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, MemoryError):
        raise SystemExit(TOO_LARGE) from None
    except Exception:
        raise SystemExit(INVALID) from None

    budget = cfg.max_output_bytes if animated else cfg.static_bytes
    for step, quality in enumerate(cfg.webp_quality_steps):
        if step:
            edge = max(1, int(max(frames[0].size) * cfg.webp_scale_step))
            for frame in frames:
                frame.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        result = BytesIO()
        extra = dict(save_all=True, append_images=frames[1:], duration=durations, loop=0) if animated else {}
        frames[0].save(result, format="WEBP", quality=quality, method=cfg.webp_method, **extra)
        if result.tell() <= budget:
            return result.getvalue()
    raise SystemExit(TOO_LARGE)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("avatar", "emote"):
        raise SystemExit(INVALID)
    policy = SimpleNamespace(**json.loads(sys.argv[2]))
    _limits(policy)
    raw = sys.stdin.buffer.read(policy.max_upload_bytes + 1)
    if len(raw) > policy.max_upload_bytes:
        raise SystemExit(TOO_LARGE)
    sys.stdout.buffer.write(_convert(raw, sys.argv[1], policy))
