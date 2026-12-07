#!/usr/bin/env python3
"""가사 자막 영상 자동 제작.

폴더 하나에 노래 파일, 장면 사진들, 가사타이밍.txt를 넣고 실행하면
  - 구간([Verse 1], [Chorus] ...)마다 사진이 바뀌고 천천히 확대·축소되며
  - 가사가 노래에 맞춰 화면 아래에 나오는
  - 1080p 영상(가사영상.mp4)을 만들어 줍니다.

사용법:
    python make_lyric_video.py 베드로의기도             # 영상 만들기
    python make_lyric_video.py 베드로의기도 --preview 40 # 앞 40초만 빠르게 확인
    python make_lyric_video.py 베드로의기도 --dry-run    # 장면·가사 시간표만 확인

폴더 안에 넣을 것:
    노래.mp3            Suno에서 받은 노래 한 곡
    01.jpg, 02.jpg ...  장면 사진 (번호 순서대로 구간에 하나씩)
    가사타이밍.txt      가사타이밍.html로 만든 파일
    제목.txt   (선택)   첫 화면에 띄울 제목. 없으면 폴더 이름을 써요.
    font.ttf   (선택)   다른 글꼴을 쓰고 싶을 때
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_video import (AUDIO_EXTS, IMAGE_EXTS, TARGET_LUFS, duration_of, is_rain,  # noqa: E402
                        find_ffmpeg, natural_key, read_text, timestamp)

W, H = 1920, 1080
FPS = 24
SCENE_FADE = 1.0      # 사진이 바뀔 때 겹치는 시간(초)
ZOOM = 0.08           # 한 장면 동안 확대·축소되는 정도 (8%)
MIN_SCENE_SEC = 3.0   # 이보다 짧은 구간은 앞 장면에 합쳐요
MAX_LINE_SEC = 7.0    # 가사 한 줄이 화면에 머무는 최대 시간
LAST_LINE_SEC = 6.0
LYRIC_SIZE = 64
TITLE_SIZE = 112
BOTTOM_MARGIN = 120

TIMING_FILE = "가사타이밍.txt"
TITLE_FILE = "제목.txt"
OUTPUT_VIDEO = "가사영상.mp4"

FONT_CANDIDATES = [
    "C:/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/Library/Fonts/NanumGothicBold.ttf",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]

TIME_LINE = re.compile(r"^\s*\[?(\d+):(\d{1,2}(?:\.\d+)?)\]?\s*(.*)$")


# ---------------------------------------------------------------- 재료 읽기

def find_font(folder: Path) -> str:
    for p in sorted(folder.iterdir(), key=natural_key):
        if p.suffix.lower() in (".ttf", ".otf", ".ttc"):
            return str(p)
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    sys.exit("한글 글꼴을 찾지 못했어요. 폴더에 font.ttf (예: 나눔고딕)를 넣어 주세요.")


def parse_timing(path: Path):
    entries = []
    for raw in read_text(path).splitlines():
        if not raw.strip():
            continue
        m = TIME_LINE.match(raw)
        if not m:
            print(f"⚠️  시간이 없는 줄은 건너뛰어요: {raw.strip()}")
            continue
        text = m.group(3).strip()
        if not text or re.fullmatch(r"\[\s*end\s*\]", text, re.I):
            continue
        t = int(m.group(1)) * 60 + float(m.group(2))
        entries.append((t, text, text.startswith("[")))
    entries.sort(key=lambda e: e[0])
    return entries


def plan_scenes(entries, images, total):
    starts = [t for t, _, is_section in entries if is_section]
    if not starts:  # 구간 표시가 없으면 사진을 고르게 나눠요
        starts = [total * i / len(images) for i in range(len(images))]
    starts = sorted(s for s in starts if s < total - MIN_SCENE_SEC)
    if not starts or starts[0] > 0:
        starts.insert(0, 0.0)
    merged = [starts[0]]
    for s in starts[1:]:
        if s - merged[-1] >= MIN_SCENE_SEC:
            merged.append(s)
    return [(s, images[i % len(images)]) for i, s in enumerate(merged)]


def plan_lines(entries, total, title):
    lyrics = [(t, text) for t, text, is_section in entries if not is_section and t < total]
    events = []
    if title and lyrics and lyrics[0][0] >= 4:
        events.append((1.0, lyrics[0][0] - 0.8, title, True))
    for i, (t, text) in enumerate(lyrics):
        end = lyrics[i + 1][0] - 0.05 if i + 1 < len(lyrics) else t + LAST_LINE_SEC
        end = min(end, t + MAX_LINE_SEC, total)
        if end - t >= 0.3:
            events.append((t, end, text, False))
    return events


# ---------------------------------------------------------------- 자막 그림

def bottom_shade() -> Image.Image:
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(shade)
    band = 380
    for i in range(band):
        alpha = int(150 * (i / band) ** 1.6)
        draw.line([(0, H - band + i), (W, H - band + i)], fill=(0, 0, 0, alpha))
    return shade


def wrap(draw, text, font, max_width):
    if draw.textlength(text, font=font) <= max_width:
        return [text]
    words, lines, line = text.split(" "), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line]


def render_text(base: Image.Image, text: str, font_path: str, size: int, center_y: float | None):
    font = ImageFont.truetype(font_path, size)
    img = base.copy()
    draw = ImageDraw.Draw(img)
    lines = wrap(draw, text, font, W - 320)
    line_h = int(size * 1.35)
    block_h = line_h * len(lines)
    y0 = int(center_y - block_h / 2) if center_y is not None else H - BOTTOM_MARGIN - block_h

    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    for i, line in enumerate(lines):
        x = (W - draw.textlength(line, font=font)) / 2
        sdraw.text((x, y0 + i * line_h + 4), line, font=font, fill=(0, 0, 0, 200))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(6)))

    for i, line in enumerate(lines):
        x = (W - draw.textlength(line, font=font)) / 2
        draw.text((x, y0 + i * line_h), line, font=font, fill=(255, 255, 255, 255),
                  stroke_width=2, stroke_fill=(0, 0, 0, 160))
    return img


def build_subtitle_track(events, total, font_path, workdir: Path) -> Path:
    shade = bottom_shade()
    shade.save(workdir / "blank.png")
    timeline, cur = [], 0.0
    for k, (a, b, text, is_title) in enumerate(events):
        a = max(a, cur)
        if b - a < 0.05:
            continue
        if a - cur > 0.01:
            timeline.append(("blank.png", a - cur))
        name = f"line{k:03d}.png"
        if is_title:
            img = render_text(Image.new("RGBA", (W, H), (0, 0, 0, 0)), text, font_path, TITLE_SIZE, H / 2)
        else:
            img = render_text(shade, text, font_path, LYRIC_SIZE, None)
        img.save(workdir / name)
        timeline.append((name, b - a))
        cur = b
    if total - cur > 0.01:
        timeline.append(("blank.png", total - cur))

    lines = ["ffconcat version 1.0"]
    for name, dur in timeline:
        lines += [f"file '{name}'", f"duration {dur:.3f}"]
    lines.append(f"file '{timeline[-1][0]}'")  # 마지막 장면 길이가 지켜지도록 한 번 더
    track = workdir / "subs.ffconcat"
    track.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return track


# ---------------------------------------------------------------- 영상

def build_command(ffmpeg, track, scenes, song, total, out_path):
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-stats",
           "-f", "concat", "-safe", "0", "-i", str(track)]
    for _, image in scenes:
        cmd += ["-i", str(image)]
    cmd += ["-i", str(song)]

    parts = []
    starts = [s for s, _ in scenes]
    for i, start in enumerate(starts):
        end = starts[i + 1] + SCENE_FADE if i + 1 < len(starts) else total
        frames = max(int(round((end - start) * FPS)), 1)
        zoom = (f"1+{ZOOM}*on/{frames}" if i % 2 == 0 else f"1+{ZOOM}-{ZOOM}*on/{frames}")
        parts.append(
            f"[{i + 1}:v]scale=2880:1620:force_original_aspect_ratio=increase,crop=2880:1620,setsar=1,"
            f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
            f"format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
    last = "v0"
    for i in range(1, len(starts)):
        parts.append(f"[{last}][v{i}]xfade=transition=fade:duration={SCENE_FADE}:offset={starts[i]:.3f}[x{i}]")
        last = f"x{i}"
    parts.append(f"[0:v]fps={FPS},format=rgba[subs]")
    parts.append(f"[{last}][subs]overlay=0:0:format=auto,format=yuv420p[vout]")
    parts.append(f"[{len(scenes) + 1}:a]loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000[aout]")

    cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "320k", "-t", f"{total:.2f}", "-movflags", "+faststart",
            str(out_path)]
    return cmd


def main() -> None:
    parser = argparse.ArgumentParser(description="가사 자막 영상 자동 제작")
    parser.add_argument("folder", help="노래, 장면 사진, 가사타이밍.txt가 들어 있는 폴더")
    parser.add_argument("--dry-run", action="store_true", help="영상은 만들지 않고 시간표만 확인")
    parser.add_argument("--preview", type=float, metavar="초", help="앞부분 몇 초만 빠르게 만들어 확인")
    args = parser.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"폴더를 찾을 수 없어요: {folder}")

    songs = sorted((p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXTS and not is_rain(p)), key=natural_key)
    images = sorted((p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS), key=natural_key)
    timing = folder / TIMING_FILE
    if not songs:
        sys.exit("노래 파일(mp3 등)이 없어요.")
    if not images:
        sys.exit("장면 사진(jpg/png)이 없어요.")
    if not timing.exists():
        sys.exit(f"{TIMING_FILE}이 없어요. 가사타이밍.html로 만들어서 폴더에 넣어 주세요.")
    if len(songs) > 1:
        print(f"ℹ️  노래 파일이 여러 개라 첫 번째({songs[0].name})를 써요.")
    song = songs[0]

    ffmpeg = find_ffmpeg()
    total = duration_of(ffmpeg, song)
    if args.preview:
        total = min(total, args.preview)
    title_file = folder / TITLE_FILE
    title = read_text(title_file).strip().splitlines()[0] if title_file.exists() else folder.name

    entries = parse_timing(timing)
    scenes = plan_scenes(entries, images, total)
    events = plan_lines(entries, total, title)
    font_path = find_font(folder)

    print(f"🎵 {song.name} ({timestamp(total, False)})  /  장면 {len(scenes)}개  /  가사 {len(events)}줄")
    for start, image in scenes:
        print(f"   🖼  {timestamp(start, False)}  {image.name}")
    if len(images) < len(scenes):
        print(f"ℹ️  사진({len(images)}장)이 구간({len(scenes)}개)보다 적어서 처음 사진부터 다시 써요.")
    if args.dry_run:
        for a, b, text, _ in events:
            print(f"   💬 {timestamp(a, False)}~{timestamp(b, False)}  {text}")
        return

    out_path = folder / (f"미리보기_{OUTPUT_VIDEO}" if args.preview else OUTPUT_VIDEO)
    with tempfile.TemporaryDirectory() as tmp:
        track = build_subtitle_track(events, total, font_path, Path(tmp))
        print("🎬 영상 만드는 중... (노래 길이와 비슷하거나 조금 더 걸려요)")
        result = subprocess.run(build_command(ffmpeg, track, scenes, song, total, out_path))
    if result.returncode != 0:
        sys.exit("❌ 영상 만들기에 실패했어요. 위의 오류 메시지를 확인해 주세요.")
    print(f"✅ 완성: {out_path}")


if __name__ == "__main__":
    main()
