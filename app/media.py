"""Xử lý video bằng ffmpeg: nối video mẫu (giới thiệu sản phẩm) vào cuối video trước khi đăng."""
import json
import random
import shutil
import subprocess
from pathlib import Path

from .config import DATA_DIR, VIDEO_EXTS

MERGED_DIR = DATA_DIR / "merged"   # video đã nối, xoá ngay sau khi đăng xong
MERGED_DIR.mkdir(parents=True, exist_ok=True)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(Exception):
    pass


def _bin(name: str) -> str:
    p = shutil.which(name)
    if not p:
        raise MediaError(f"Không tìm thấy {name} — cần cài ffmpeg để nối video mẫu")
    return p


def probe(path: str) -> dict:
    out = subprocess.run(
        [_bin("ffprobe"), "-v", "error", "-show_entries",
         "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", path],
        capture_output=True, text=True, creationflags=_NO_WINDOW)
    if out.returncode:
        raise MediaError(f"Không đọc được video {Path(path).name}: {out.stderr.strip()[:300]}")
    info = json.loads(out.stdout or "{}")
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise MediaError(f"File không có hình: {Path(path).name}")
    try:
        n, d = (v.get("r_frame_rate") or "30/1").split("/")
        fps = float(n) / float(d or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    return {
        "w": int(v["width"]), "h": int(v["height"]),
        "fps": fps if 10 <= fps <= 60 else 30.0,
        "audio": any(s.get("codec_type") == "audio" for s in streams),
        "dur": float(info.get("format", {}).get("duration") or 0),
    }


def list_outros(folder: str) -> list[Path]:
    p = Path(folder or "")
    if not p.is_dir():
        return []
    return sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXTS)


def resolve_outro(folder: str, name: str) -> Path:
    p = Path(name)
    return p if p.is_absolute() else Path(folder or "") / name


def append_outro(video: str, outro, tag, bg: str = "blur") -> Path:
    """Nối video `outro` vào cuối `video`. Video mẫu được co cho vừa khung hình của video chính
    (khác tỉ lệ thì phần trống là nền mờ — bg='blur' — hoặc viền đen — bg='black'), cùng fps;
    video thiếu tiếng thì chèn tiếng im lặng."""
    outro = str(outro)
    if not Path(outro).is_file():
        raise MediaError(f"Không tìm thấy video mẫu: {outro}")
    a, b = probe(video), probe(outro)
    W, H = a["w"] // 2 * 2, a["h"] // 2 * 2
    fps = round(a["fps"], 3)

    cmd = [_bin("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", "-i", video, "-i", outro]
    extra = 2
    if a["audio"]:
        a_main = "[0:a]"
    else:
        cmd += ["-f", "lavfi", "-t", f"{max(a['dur'], 0.1):.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        a_main, extra = f"[{extra}:a]", extra + 1
    if b["audio"]:
        a_out = "[1:a]"
    else:
        cmd += ["-f", "lavfi", "-t", f"{max(b['dur'], 0.1):.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        a_out = f"[{extra}:a]"

    tail = f"setsar=1,fps={fps},format=yuv420p"
    fit = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,{tail}"
    if bg == "blur" and abs(b["w"] / b["h"] - W / H) > 0.02:
        # khác tỉ lệ -> nền là chính video mẫu phóng to + làm mờ, hình rõ đặt giữa (thay cho viền đen)
        v1 = (f"[1:v]split[o1][o2];"
              f"[o1]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=25:3,setsar=1[bg];"
              f"[o2]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{tail}[v1]")
    else:
        v1 = f"[1:v]{fit}[v1]"
    aud = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
    graph = (f"[0:v]{fit}[v0];{v1};{a_main}{aud}[a0];{a_out}{aud}[a1];"
             f"[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    out = MERGED_DIR / f"job{tag}_{random.randint(1000, 9999)}.mp4"
    cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=_NO_WINDOW)
    if r.returncode or not out.is_file():
        out.unlink(missing_ok=True)
        raise MediaError(f"Lỗi nối video mẫu: {r.stderr.strip()[-400:]}")
    return out
