"""Draw the agent's cursor onto an iPhone screen recording.

The phone app records every touch the agent makes (coordinates in points plus
the phone's clock at start and end) and serves it at /debug/trace. A screen
recording made on the same phone carries its start time, so the two line up.
This script reads both and writes a new video in which a cursor glides to each
tap, presses, and follows each scroll.

    uv run cursor recording.mp4                              # fetches the trace from the phone
    uv run cursor recording.mp4 --name Grok --badge logo.png # name and logo on the cursor
    uv run cursor recording.mp4 --style bubble               # other looks: bubble, pin, arrow
    uv run cursor recording.mp4 --trace t.json               # use a saved trace
    uv run cursor recording.mp4 --offset 0.4                 # shift every touch later by 0.4 s

The trace lives in the phone app's memory and is lost when the app restarts,
so run this (or at least fetch the trace) before reinstalling. The fetched
trace is saved next to the video as <video>.trace.json.

Needs ffmpeg and ffprobe on PATH, and Pillow.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageStat

from .config import public_url, read_env

TOUCH_LAG = 0.15  # seconds between the phone accepting a touch request and the finger landing
GLIDE = 0.45  # seconds the cursor takes to travel to the next touch
RIPPLE = 0.5  # seconds a tap ring takes to expand and fade
IDLE_HIDE = 3.0  # seconds without activity before the cursor fades out


# ------------------------------------------------------------------ inputs


def probe(video: Path) -> dict:
    """Read size, frame rate, duration and start time of a video.

    Returns:
        Dict with w, h, fps, duration and start (unix seconds, or None if the
        file carries no creation time).
    """
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout
    info = json.loads(out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []):
        rot = int(sd.get("rotation", rot) or rot)
    if abs(rot) in (90, 270):
        w, h = h, w
    tags = {**info["format"].get("tags", {}), **v.get("tags", {})}
    start = None
    for key in ("com.apple.quicktime.creationdate", "creation_time"):
        if tags.get(key):
            try:
                start = datetime.fromisoformat(tags[key].replace("Z", "+00:00")).timestamp()
                break
            except ValueError:
                pass
    return {"w": w, "h": h, "fps": min(round(fps) or 30, 60), "duration": float(info["format"]["duration"]), "start": start}


def phone_config() -> tuple[str, str] | None:
    """The tunnel address and control token from .env.

    Returns:
        (base url, control token), or None when setup hasn't been run.
    """
    env = read_env()
    if env.get("AGENT_HANDLE") and env.get("CONTROL_TOKEN"):
        return public_url(env["AGENT_HANDLE"]), env["CONTROL_TOKEN"]
    return None


def fetch_trace(since: float) -> dict:
    """Download the touch trace from the phone app."""
    found = phone_config()
    if not found:
        sys.exit("Not set up yet (run `uv run setup`), or pass --trace <file.json>.")
    base, token = found
    req = urllib.request.Request(f"{base}/debug/trace?since={since:.3f}&k={token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"Couldn't fetch the trace from the phone ({exc}). Is Inkbox Remote running? Or pass --trace.")


# ------------------------------------------------------------------ timeline


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


class Timeline:
    """Where the cursor is, and what it is doing, at any video time."""

    def __init__(self, trace: dict, start: float, scale: float, snap=None):
        self.segs: list[dict] = []
        self.captions: list[tuple[float, str]] = []
        touches = [e for e in trace["events"] if e["kind"] in ("tap", "double_tap", "long_press", "drag", "flick")]
        touches.sort(key=lambda e: e["t0"])
        self.snapped = 0
        for e in touches:
            t = e["t0"] - start + TOUCH_LAG
            hit = snap(e["t0"] - start, e["t1"] - start) if snap else None
            if hit is not None:
                t = hit
                self.snapped += 1
            a = (e["x"] * scale, e["y"] * scale)
            seg = {"kind": e["kind"], "t": t, "a": a, "b": a, "dur": 0.0}
            if "x2" in e:
                seg["b"] = (e["x2"] * scale, e["y2"] * scale)
                dist = math.dist(a, seg["b"]) / scale
                # a flick is quick; a drag lasts about as long as the call took
                seg["dur"] = max(0.18, min(0.45, dist / 1200.0)) if e["kind"] == "flick" else max(0.25, min(1.5, e["t1"] - e["t0"] - 0.3))
            elif e["kind"] == "long_press":
                seg["dur"] = max(0.5, min(2.0, e["t1"] - e["t0"] - 0.3))
            self.segs.append(seg)
        for e in trace["events"]:
            if e["kind"] == "label":
                self.captions.append((e["t0"] - start, e.get("text", "")))
        self.captions.sort()

    def touch_times(self) -> list[float]:
        return [s["t"] for s in self.segs]

    def state(self, t: float) -> dict | None:
        """Cursor state at video time `t`.

        Returns:
            Dict with pos, alpha, pressed, rings (list of (center, progress)),
            trail (segment being dragged, or None); None when hidden.
        """
        if not self.segs:
            return None
        nxt = next((i for i, s in enumerate(self.segs) if s["t"] > t), None)
        prev = (nxt - 1) if nxt is not None else len(self.segs) - 1
        rings, trail, pressed = [], None, False

        if prev >= 0:
            p = self.segs[prev]
            end = p["t"] + p["dur"]
            if p["dur"] and t <= end:
                k = (t - p["t"]) / p["dur"]
                pos = (p["a"][0] + (p["b"][0] - p["a"][0]) * ease(k), p["a"][1] + (p["b"][1] - p["a"][1]) * ease(k)) if p["b"] != p["a"] else p["a"]
                pressed = True
                trail = (p["a"], pos) if p["b"] != p["a"] else None
            else:
                pos = p["b"]
            if t - p["t"] < RIPPLE:
                rings.append((p["a"], (t - p["t"]) / RIPPLE))
            if p["kind"] == "double_tap" and 0 <= t - p["t"] - 0.16 < RIPPLE:
                rings.append((p["a"], (t - p["t"] - 0.16) / RIPPLE))
            if t - p["t"] < 0.12:
                pressed = True
            idle = t - end
        else:
            pos, idle = self.segs[0]["a"], 1e9

        alpha = 1.0 if idle < IDLE_HIDE else max(0.0, 1 - (idle - IDLE_HIDE) / 0.5)
        if nxt is not None:
            n = self.segs[nxt]
            lead = n["t"] - t
            origin = pos
            if prev < 0:
                origin = (n["a"][0] + 60, n["a"][1] + 90)  # first appearance: slide in from nearby
            if lead <= GLIDE:
                k = ease(1 - lead / GLIDE)
                pos = (origin[0] + (n["a"][0] - origin[0]) * k, origin[1] + (n["a"][1] - origin[1]) * k)
            elif prev < 0:
                pos = origin
            alpha = max(alpha, 1.0 if lead <= GLIDE + 0.25 else 0.0 if prev < 0 else alpha)
            if prev < 0 and GLIDE < lead <= GLIDE + 0.25:
                alpha = 1 - (lead - GLIDE) / 0.25
        if alpha <= 0 and not rings:
            return None
        return {"pos": pos, "alpha": alpha, "pressed": pressed, "rings": rings, "trail": trail}

    def caption(self, t: float) -> str:
        cur = ""
        for ct, text in self.captions:
            if ct - 0.2 <= t <= ct + 2.5:
                cur = text
        return cur


# ------------------------------------------------------------------ drawing


STYLES = ("tag", "bubble", "pin", "arrow")
FONTS = ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/SFCompact.ttf", "/System/Library/Fonts/Helvetica.ttc")


def _face(badge: Path | None, px: int) -> Image.Image | None:
    """The logo cut to a circle of `px` pixels, or None when there is no logo."""
    if not badge or not badge.exists():
        return None
    logo = Image.open(badge).convert("RGBA")
    box = logo.getbbox()
    logo = logo.crop(box) if box else logo
    w, h = logo.size
    k = 0.86  # trim the rounded-square corners of an app icon
    logo = logo.crop((int(w * (1 - k) / 2), int(h * (1 - k) / 2), int(w * (1 + k) / 2), int(h * (1 + k) / 2))).resize((px, px), Image.LANCZOS)
    mask = Image.new("L", (px * 2, px * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, px * 2 - 1, px * 2 - 1), fill=255)
    out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    out.paste(logo, (0, 0), mask.resize((px, px), Image.LANCZOS))
    return out


def _shadowed(canvas: Image.Image, shape: Image.Image, dx: float, dy: float, blur: float, strength: int) -> Image.Image:
    """Put `shape` on `canvas` with a soft drop shadow under it."""
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    alpha = shape.getchannel("A").point(lambda a: a * strength // 255)
    sh.paste((0, 0, 0, 255), (int(dx), int(dy)), alpha)
    canvas = Image.alpha_composite(canvas, sh.filter(ImageFilter.GaussianBlur(blur)))
    return Image.alpha_composite(canvas, shape)


def _arrow(layer: Image.Image, ox: float, oy: float, u: float, fill=(17, 17, 17, 255), edge=(255, 255, 255, 255)) -> None:
    """A rounded pointer arrow with its tip at (ox, oy), about 78 units tall."""
    pts = [(ox + x * u, oy + y * u) for x, y in [(4, 4), (4, 74), (24, 55), (56, 55)]]
    d = ImageDraw.Draw(layer)
    d.polygon(pts, fill=edge)
    d.line(pts + [pts[0], pts[1]], fill=edge, width=int(15 * u), joint="curve")
    d.polygon(pts, fill=fill)
    d.line(pts + [pts[0], pts[1]], fill=fill, width=int(6 * u), joint="curve")


def make_cursor(size: int, badge: Path | None, style: str = "tag", name: str = "Agent") -> tuple[Image.Image, tuple[int, int]]:
    """Build the cursor picture.

    Args:
        size: Base size in video pixels (roughly the arrow's height).
        badge: Logo image, or None.
        style: "tag" (arrow with a name tag), "bubble" (round touch dot with the
            logo), "pin" (the logo in a circle with a pointed tip) or "arrow".
        name: Text for the name tag.

    Returns:
        (RGBA image, hotspot: where the touch point sits inside it).
    """
    ss = 4
    u = size * ss / 100.0
    pad = int(40 * u)
    big = Image.new("RGBA", (int(520 * u) + pad * 2, int(300 * u) + pad * 2), (0, 0, 0, 0))
    shape = Image.new("RGBA", big.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(shape)
    ox = oy = pad
    hot = (pad, pad)

    if style == "bubble":
        r = 62 * u
        cx = cy = pad + r + 8 * u
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 70), outline=(255, 255, 255, 235), width=int(6 * u))
        face = _face(badge, int(88 * u))
        if face:
            shape.alpha_composite(face, (int(cx - face.width / 2), int(cy - face.height / 2)))
        else:
            d.ellipse((cx - 30 * u, cy - 30 * u, cx + 30 * u, cy + 30 * u), fill=(255, 255, 255, 230))
        hot = (int(cx), int(cy))
    elif style == "pin":
        r = 58 * u
        cx = cy = pad + 84 * u
        tip = (ox + 2 * u, oy + 2 * u)
        ang = math.atan2(cy - tip[1], cx - tip[0])
        spread = 0.62
        base = [(cx - r * math.cos(ang - spread), cy - r * math.sin(ang - spread)), (cx - r * math.cos(ang + spread), cy - r * math.sin(ang + spread))]
        d.polygon([tip, base[0], base[1]], fill=(255, 255, 255, 255))
        d.line([base[0], tip, base[1]], fill=(255, 255, 255, 255), width=int(8 * u), joint="curve")
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255, 255))
        face = _face(badge, int((r - 8 * u) * 2))
        if face:
            shape.alpha_composite(face, (int(cx - face.width / 2), int(cy - face.height / 2)))
        else:
            d.ellipse((cx - r + 10 * u, cy - r + 10 * u, cx + r - 10 * u, cy + r - 10 * u), fill=(17, 17, 17, 255))
    else:
        _arrow(shape, ox, oy, u)
        d = ImageDraw.Draw(shape)
        if style == "tag":
            font = None
            for f in FONTS:
                try:
                    font = ImageFont.truetype(f, int(40 * u))
                    try:
                        font.set_variation_by_name("Semibold")
                    except Exception:  # noqa: BLE001
                        pass
                    break
                except OSError:
                    continue
            font = font or ImageFont.load_default(size=int(40 * u))
            face = _face(badge, int(50 * u))
            tw = d.textlength(name, font=font)
            x0, y0, hh = ox + 40 * u, oy + 66 * u, 66 * u
            ww = (8 * u + face.width + 10 * u if face else 22 * u) + tw + 24 * u
            d.rounded_rectangle((x0, y0, x0 + ww, y0 + hh), radius=hh / 2, fill=(255, 255, 255, 255))
            d.rounded_rectangle((x0 + 4 * u, y0 + 4 * u, x0 + ww - 4 * u, y0 + hh - 4 * u), radius=hh / 2, fill=(17, 17, 17, 255))
            tx = x0 + 22 * u
            if face:
                shape.alpha_composite(face, (int(x0 + 8 * u), int(y0 + (hh - face.height) / 2)))
                tx = x0 + 8 * u + face.width + 10 * u
            d = ImageDraw.Draw(shape)
            box = d.textbbox((0, 0), name, font=font)
            d.text((tx, y0 + (hh - (box[3] - box[1])) / 2 - box[1]), name, font=font, fill=(255, 255, 255, 255))
        elif badge:
            face = _face(badge, int(64 * u))
            if face:
                bx, by = int(ox + 44 * u), int(oy + 58 * u)
                d.ellipse((bx - 5 * u, by - 5 * u, bx + face.width + 5 * u, by + face.height + 5 * u), fill=(255, 255, 255, 255))
                shape.alpha_composite(face, (bx, by))
        hot = (int(ox + 4 * u), int(oy + 4 * u))

    big = _shadowed(big, shape, 3 * u, 7 * u, 7 * u, 120)
    box = big.getbbox() or (0, 0, big.width, big.height)
    box = (max(0, box[0] - 4), max(0, box[1] - 4), min(big.width, box[2] + 4), min(big.height, box[3] + 4))
    big = big.crop(box)
    hot = (hot[0] - box[0], hot[1] - box[1])
    w, h = max(1, big.width // ss), max(1, big.height // ss)
    return big.resize((w, h), Image.LANCZOS), (hot[0] // ss, hot[1] // ss)


def fade(img: Image.Image, alpha: float) -> Image.Image:
    if alpha >= 0.999:
        return img
    out = img.copy()
    out.putalpha(out.getchannel("A").point(lambda a: int(a * alpha)))
    return out


def draw_frame(frame: Image.Image, st: dict, cursor: Image.Image, hot: tuple[int, int], unit: float) -> None:
    """Composite rings, drag trail and the cursor onto one RGB frame, in place."""
    x, y = st["pos"]
    r_max = unit * 0.62
    m = int(r_max + 8)
    boxes = [(int(c[0]) - m, int(c[1]) - m, int(c[0]) + m, int(c[1]) + m) for c, _ in st["rings"]]
    if st["trail"]:
        (ax, ay), (bx, by) = st["trail"]
        boxes.append((int(min(ax, bx)) - m, int(min(ay, by)) - m, int(max(ax, bx)) + m, int(max(ay, by)) + m))
    if boxes:
        x0 = max(0, min(b[0] for b in boxes)); y0 = max(0, min(b[1] for b in boxes))
        x1 = min(frame.width, max(b[2] for b in boxes)); y1 = min(frame.height, max(b[3] for b in boxes))
        if x1 > x0 and y1 > y0:
            ss = 2
            layer = Image.new("RGBA", ((x1 - x0) * ss, (y1 - y0) * ss), (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            if st["trail"]:
                (ax, ay), (bx, by) = st["trail"]
                d.line([((ax - x0) * ss, (ay - y0) * ss), ((bx - x0) * ss, (by - y0) * ss)], fill=(255, 255, 255, 120), width=int(unit * 0.16 * ss))
            for (cx, cy), k in st["rings"]:
                r = r_max * (0.25 + 0.75 * ease(k)) * ss
                a = int(230 * (1 - k) ** 1.3)
                c = ((cx - x0) * ss, (cy - y0) * ss)
                d.ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), fill=(255, 255, 255, a // 4), outline=(255, 255, 255, a), width=max(2, int(unit * 0.07 * ss)))
                d.ellipse((c[0] - r - 2 * ss, c[1] - r - 2 * ss, c[0] + r + 2 * ss, c[1] + r + 2 * ss), outline=(0, 0, 0, a // 3), width=ss)
            layer = layer.resize((x1 - x0, y1 - y0), Image.LANCZOS)
            region = frame.crop((x0, y0, x1, y1)).convert("RGBA")
            frame.paste(Image.alpha_composite(region, layer).convert("RGB"), (x0, y0))
    if st["alpha"] > 0:
        cur = cursor
        if st["pressed"]:
            s = 0.88
            small = cursor.resize((int(cursor.width * s), int(cursor.height * s)), Image.LANCZOS)
            cur = Image.new("RGBA", cursor.size, (0, 0, 0, 0))
            cur.paste(small, (int(hot[0] * (1 - s)), int(hot[1] * (1 - s))))
        cur = fade(cur, st["alpha"])
        px, py = int(round(x)) - hot[0], int(round(y)) - hot[1]
        x0, y0 = max(0, px), max(0, py)
        x1, y1 = min(frame.width, px + cur.width), min(frame.height, py + cur.height)
        if x1 > x0 and y1 > y0:
            part = cur.crop((x0 - px, y0 - py, x1 - px, y1 - py))
            region = frame.crop((x0, y0, x1, y1)).convert("RGBA")
            frame.paste(Image.alpha_composite(region, part).convert("RGB"), (x0, y0))


# ------------------------------------------------------------------ sync


def motion_profile(video: Path, duration: float, rate: int = 20) -> list[float]:
    """How much the picture changes between frames, sampled `rate` times a second."""
    w, h = 36, 78
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps={rate},scale={w}:{h}", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    )
    n = len(p.stdout) // (w * h)
    frames = [Image.frombytes("L", (w, h), p.stdout[i * w * h : (i + 1) * w * h]) for i in range(n)]
    return [0.0] + [ImageStat.Stat(ImageChops.difference(a, b)).mean[0] for a, b in zip(frames, frames[1:])]


def make_snapper(video: Path, duration: float):
    """Build a function that finds when the screen reacted to a touch.

    The phone knows when it started and finished each touch request, but not the
    instant the finger landed inside that span (a busy app can take seconds).
    The screen starting to change is the best sign of it, so look for that.

    Returns:
        snap(t0, t1) -> video time of the touch, or None when the picture
        didn't visibly change in that span.
    """
    rate = 20
    prof = motion_profile(video, duration, rate)
    if not prof:
        return None
    quiet = sorted(prof)[len(prof) // 2]  # typical frame-to-frame change (noise, video playing)

    def snap(t0: float, t1: float) -> float | None:
        lo, hi = max(1, int((t0 - 0.3) * rate)), min(len(prof), int((t1 + 0.3) * rate) + 1)
        window = prof[lo:hi]
        if not window:
            return None
        need = max(1.2, quiet * 4, max(window) * 0.3)
        for i, v in enumerate(window):
            if v >= need:
                return max(0.0, (lo + i) / rate - 0.08)
        return None

    return snap


# ------------------------------------------------------------------ main


def render(video: Path, out: Path, trace: dict, info: dict, start: float, badge: Path | None, size: float, captions: bool, snap=None, style: str = "tag", name: str = "Agent") -> int:
    """Write `out`: the video with the cursor drawn in. Returns the number of touches drawn."""
    W, H, fps = info["w"], info["h"], info["fps"]
    sw = trace.get("screen", {}).get("w") or 0
    if not sw:
        sys.exit("The trace has no screen size (no action finished in it yet).")
    scale = W / sw
    tl = Timeline(trace, start, scale, snap)
    if snap:
        print(f"Timing: matched {tl.snapped} of {len(tl.segs)} touches to the moment the screen reacted")
    in_range = [t for t in tl.touch_times() if -1 <= t <= info["duration"] + 1]
    unit = W * 0.11 * size
    cursor, hot = make_cursor(int(unit * 0.62), badge, style, name)

    dec = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps={fps}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        stdout=subprocess.PIPE,
    )
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
         "-i", str(video), "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-preset", "medium", "-crf", "17",
         "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", "-shortest", str(out)],
        stdin=subprocess.PIPE,
    )
    assert dec.stdout and enc.stdin
    size_b, n = W * H * 3, 0
    font = None
    while True:
        buf = dec.stdout.read(size_b)
        if len(buf) < size_b:
            break
        t = n / fps
        st = tl.state(t)
        cap = tl.caption(t) if captions else ""
        if st or cap:
            frame = Image.frombuffer("RGB", (W, H), buf, "raw", "RGB", 0, 1).copy()
            if cap:
                font = font or ImageFont.load_default(size=int(W * 0.034))
                d = ImageDraw.Draw(frame, "RGBA")
                tw = d.textlength(cap[:60], font=font)
                bx, by = (W - tw) / 2, H * 0.9
                d.rounded_rectangle((bx - 18, by - 10, bx + tw + 18, by + W * 0.034 + 16), radius=16, fill=(0, 0, 0, 170))
                d.text((bx, by), cap[:60], font=font, fill=(255, 255, 255, 255))
            if st:
                draw_frame(frame, st, cursor, hot, unit)
            buf = frame.tobytes()
        enc.stdin.write(buf)
        n += 1
        if n % (fps * 5) == 0:
            print(f"  {t:5.0f}s / {info['duration']:.0f}s", end="\r", file=sys.stderr, flush=True)
    enc.stdin.close()
    dec.wait()
    if enc.wait() != 0:
        sys.exit("ffmpeg failed while writing the output.")
    return len(in_range)


def main() -> None:
    ap = argparse.ArgumentParser(description="Draw the agent's cursor onto an iPhone screen recording.")
    ap.add_argument("video", type=Path, help="screen recording from the phone (.mp4 / .mov)")
    ap.add_argument("-o", "--out", type=Path, help="output file (default: <video>-cursor.mp4)")
    ap.add_argument("--trace", type=Path, help="saved trace JSON (default: fetch from the phone)")
    ap.add_argument("--start", help="when the recording started, if the file doesn't say: unix seconds or 'YYYY-MM-DD HH:MM:SS' local time")
    ap.add_argument("--offset", type=float, default=None, help="seconds to shift every touch (positive = later), if the clocks are off")
    ap.add_argument("--no-snap", action="store_true", help="don't look at the picture to time each touch; use the phone's clock only")
    ap.add_argument("--badge", type=Path, default=None, help="your agent's logo, shown on the cursor (default: none)")
    ap.add_argument("--style", choices=STYLES, default="tag", help="cursor look: tag (arrow + name tag), bubble (touch dot), pin, arrow")
    ap.add_argument("--name", default="Agent", help="text on the name tag (tag style)")
    ap.add_argument("--size", type=float, default=1.0, help="cursor size multiplier")
    ap.add_argument("--captions", action="store_true", help="also show what each action was, as a caption")
    a = ap.parse_args()

    if not a.video.exists():
        sys.exit(f"No such file: {a.video}")
    info = probe(a.video)
    start = info["start"]
    if a.start:
        try:
            start = float(a.start)
        except ValueError:
            start = datetime.strptime(a.start, "%Y-%m-%d %H:%M:%S").timestamp()
    if start is None:
        sys.exit("The video doesn't say when it was recorded. Pass --start 'YYYY-MM-DD HH:MM:SS'.")

    if a.trace:
        trace = json.loads(a.trace.read_text())
    else:
        trace = fetch_trace(start - 10)
        saved = a.video.with_suffix(".trace.json")
        saved.write_text(json.dumps(trace))
        print(f"Trace saved to {saved}")

    scale = info["w"] / (trace.get("screen", {}).get("w") or 1)
    times = Timeline(trace, start, scale).touch_times()
    inside = [t for t in times if 0 <= t <= info["duration"]]
    print(f"Video: {info['w']}x{info['h']} at {info['fps']} fps, {info['duration']:.1f} s, started {datetime.fromtimestamp(start):%Y-%m-%d %H:%M:%S}")
    print(f"Trace: {len(times)} touches, {len(inside)} of them inside the recording")
    if not inside:
        sys.exit("No touches fall inside this recording. Wrong video, or the app restarted since (the trace is kept in memory only).")

    offset = a.offset or 0.0
    snap = None if a.no_snap else make_snapper(a.video, info["duration"])
    badge = a.badge
    out = a.out or a.video.with_name(a.video.stem + "-cursor.mp4")
    n = render(a.video, out, trace, info, start - offset, badge, a.size, a.captions, snap, a.style, a.name)
    print(f"\nWrote {out} with {n} touches drawn.")


if __name__ == "__main__":
    main()
