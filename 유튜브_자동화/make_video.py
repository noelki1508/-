#!/usr/bin/env python3
"""플레이리스트 영상 자동 제작.

폴더 하나에 음악 파일(곡 순서대로)과 썸네일 사진 한 장을 넣고 실행하면
  - 곡과 곡 사이를 자연스럽게 겹쳐 이어 붙이고 (크로스페이드)
  - 유튜브 기준 음량(-14 LUFS)으로 맞춘 뒤
  - 사진을 배경으로 한 1080p 영상(완성_영상.mp4)과
  - 곡별 시작 시간 목록이 들어간 설명란(설명란.txt)을 만들어 줍니다.

사용법:
    python make_video.py 영상01            # 영상01 폴더로 영상 만들기
    python make_video.py 영상01 --dry-run  # 영상은 만들지 않고 곡 목록·시간만 확인

폴더 안에 넣을 것:
    01_Inkleaf.mp3, 02_Pagedrift.mp3 ...  음악 파일 (이름 순서 = 곡 순서)
    cover.jpg                             썸네일 사진 한 장 (jpg/png/webp)
    곡이름.txt   (선택) 한 줄에 하나씩 곡 이름. 없으면 파일 이름에서 가져와요.
    해시태그.txt (선택) 설명란 맨 아래에 붙일 해시태그.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

CHANNEL_NAME = "[채널명]"  # 채널 이름을 정하면 여기만 바꾸세요

CROSSFADE_SEC = 3.0
FADE_IN_SEC = 1.0
FADE_OUT_SEC = 3.0
TARGET_LUFS = -14
VIDEO_SIZE = (1920, 1080)
FPS = 6  # 사진 한 장짜리 영상이라 낮아도 화질은 같고 훨씬 빨라요

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".ogg"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
OUTPUT_VIDEO = "완성_영상.mp4"
OUTPUT_DESC = "설명란.txt"
DEFAULT_HASHTAGS = "#lofi #lofijazz #pianolofi #playlist #studywithme"

DESCRIPTION_TEMPLATE = """Tracklist🎧
{tracklist}

💬 마음에 드는 트랙을 댓글로 알려주세요.
👍 좋아요와 구독은 다음 음악을 만드는 큰 힘이 됩니다.

🎧 {channel} presents
Crafted with the help of AI technology.

{hashtags}
"""


def find_ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("ffmpeg을 찾을 수 없어요. install.bat을 먼저 실행하거나 "
                 "'pip install imageio-ffmpeg'을 실행해 주세요.")


def natural_key(path: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    sys.exit(f"{path.name}을 읽을 수 없어요. UTF-8로 저장해 주세요.")


def duration_of(ffmpeg: str, path: Path) -> float:
    # ffprobe 없이도 되도록 ffmpeg 정보 출력에서 길이를 읽어요.
    result = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
    if not m:
        sys.exit(f"{path.name}의 길이를 읽을 수 없어요. 깨진 파일인지 확인해 주세요.")
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def track_name(path: Path) -> str:
    name = re.sub(r"^\d+[\s._\-)]*", "", path.stem).strip()
    return name or path.stem


def timestamp(seconds: float, with_hours: bool) -> str:
    s = int(seconds)
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if with_hours else f"{m:02d}:{s:02d}"


def plan(folder: Path, ffmpeg: str, crossfade: float):
    tracks = sorted((p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXTS), key=natural_key)
    images = sorted((p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS), key=natural_key)
    if not tracks:
        sys.exit(f"'{folder}'에 음악 파일(mp3 등)이 없어요.")
    if not images:
        sys.exit(f"'{folder}'에 썸네일 사진(jpg/png)이 없어요.")
    if len(images) > 1:
        print(f"ℹ️  사진이 여러 장이라 첫 번째 사진({images[0].name})을 써요.")

    names_file = folder / "곡이름.txt"
    if names_file.exists():
        names = [l.strip() for l in read_text(names_file).splitlines() if l.strip()]
        if len(names) < len(tracks):
            sys.exit(f"곡이름.txt에는 {len(names)}개, 음악 파일은 {len(tracks)}개예요. 개수를 맞춰 주세요.")
    else:
        names = [track_name(t) for t in tracks]

    durations = [duration_of(ffmpeg, t) for t in tracks]
    if len(tracks) > 1:
        too_short = [t.name for t, d in zip(tracks, durations) if d <= crossfade * 2]
        if too_short:
            sys.exit(f"너무 짧은 곡이 있어요 (크로스페이드 {crossfade}초의 2배 이하): {', '.join(too_short)}")

    starts, t = [], 0.0
    for d in durations:
        starts.append(t)
        t += d - crossfade
    total = sum(durations) - crossfade * (len(tracks) - 1)
    return tracks, images[0], names, durations, starts, total


def build_command(ffmpeg, tracks, image, total, crossfade, fps, out_path):
    w, h = VIDEO_SIZE
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-stats",
           "-loop", "1", "-framerate", str(fps), "-i", str(image)]
    for t in tracks:
        cmd += ["-i", str(t)]

    parts = [f"[{i + 1}:a]aresample=48000,aformat=channel_layouts=stereo[a{i}]" for i in range(len(tracks))]
    last = "a0"
    for i in range(1, len(tracks)):
        parts.append(f"[{last}][a{i}]acrossfade=d={crossfade}:c1=tri:c2=tri[x{i}]")
        last = f"x{i}"
    fade_out_start = max(total - FADE_OUT_SEC, 0)
    parts.append(f"[{last}]loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000,"
                 f"afade=t=in:d={FADE_IN_SEC},afade=t=out:st={fade_out_start:.2f}:d={FADE_OUT_SEC}[aout]")
    parts.append(f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=yuv420p[vout]")

    cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "20",
            "-c:a", "aac", "-b:a", "320k", "-t", f"{total:.2f}", "-movflags", "+faststart",
            str(out_path)]
    return cmd


def main() -> None:
    parser = argparse.ArgumentParser(description="플레이리스트 영상 자동 제작")
    parser.add_argument("folder", help="음악 파일과 사진이 들어 있는 폴더")
    parser.add_argument("--dry-run", action="store_true", help="영상은 만들지 않고 곡 목록과 시간만 확인")
    parser.add_argument("--crossfade", type=float, default=CROSSFADE_SEC, help="곡 사이 겹치는 시간(초), 기본 3")
    parser.add_argument("--fps", type=int, default=FPS, help="영상 프레임 수, 기본 6")
    args = parser.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"폴더를 찾을 수 없어요: {folder}")

    ffmpeg = find_ffmpeg()
    tracks, image, names, durations, starts, total = plan(folder, ffmpeg, args.crossfade)

    with_hours = total >= 3600
    tracklist = "\n".join(f"{timestamp(s, with_hours)} {n}" for s, n in zip(starts, names))
    hashtags_file = folder / "해시태그.txt"
    hashtags = read_text(hashtags_file).strip() if hashtags_file.exists() else DEFAULT_HASHTAGS

    print(f"🎵 {len(tracks)}곡, 총 {timestamp(total, True)}  /  배경: {image.name}")
    for s, n, d, t in zip(starts, names, durations, tracks):
        print(f"   {timestamp(s, with_hours)}  {n:<20} ({timestamp(d, False)})  {t.name}")

    desc_path = folder / OUTPUT_DESC
    desc_path.write_text(DESCRIPTION_TEMPLATE.format(
        tracklist=tracklist, channel=CHANNEL_NAME, hashtags=hashtags), encoding="utf-8")
    print(f"📝 설명란 저장: {desc_path.name}")

    if args.dry_run:
        return

    out_path = folder / OUTPUT_VIDEO
    print(f"🎬 영상 만드는 중... (30분 영상 기준 몇 분 걸려요)")
    cmd = build_command(ffmpeg, tracks, image, total, args.crossfade, args.fps, out_path)
    result = subprocess.run(cmd)
    if result.returncode != 0:
        sys.exit("❌ 영상 만들기에 실패했어요. 위의 오류 메시지를 확인해 주세요.")
    print(f"✅ 완성: {out_path}")


if __name__ == "__main__":
    main()
