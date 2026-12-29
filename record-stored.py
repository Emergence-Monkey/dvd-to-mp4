"""Scan a finished MP4 with HandBrakeCLI + mutagen and record what is ACTUALLY stored.

Writes a "stored_mp4" object into mp4/<SLUG>.json so catalog.html and
pipeline-log.txt always reflect the real stored file rather than raw DVD tracks.

Usage:
    python record-stored.py <movie.mp4> [handbrake_cli_path]
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from mutagen.mp4 import MP4

DEFAULT_HB_CANDIDATES = [
    Path(r"C:\Program Files\HandBrake\HandBrakeCLI.exe"),
    Path.home() / r"AppData\Local\Microsoft\WinGet\Links\HandBrakeCLI.exe",
]


def find_hb(explicit: str | None = None) -> str | None:
    if explicit and Path(explicit).exists():
        return explicit
    for p in DEFAULT_HB_CANDIDATES:
        if p.exists():
            return str(p)
    pkg_root = Path.home() / r"AppData\Local\Microsoft\WinGet\Packages"
    if pkg_root.exists():
        hits = list(pkg_root.glob("HandBrake.HandBrake.CLI*/HandBrakeCLI.exe"))
        if hits:
            return str(hits[0])
    return None


def scan_mp4(mp4_path: Path, hb_path: str) -> dict:
    proc = subprocess.run(
        [hb_path, "--scan", "-i", str(mp4_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")

    duration = ""
    m_dur = re.search(r"Duration:\s*([0-9:.]+)", text)
    if m_dur:
        duration = m_dur.group(1)

    video = ""
    audio_tracks: list[str] = []
    subtitle_tracks: list[str] = []
    chapters = len(re.findall(r"^\s*Chapter #\d+:\d+:", text, flags=re.MULTILINE))

    for line in text.splitlines():
        m_vid = re.search(r"Stream #0:\d+.*Video:\s*([a-zA-Z0-9]+).*?(\d{3,4}x\d{3,4}).*?(\d+\s*kb/s)", line)
        if m_vid and "attached pic" not in line and not video:
            video = f"{m_vid.group(1).upper()} {m_vid.group(2)} ({m_vid.group(3)})"
            continue

        m_aud = re.search(
            r"Stream #0:\d+.*?\(([a-z]{2,3})\):\s*Audio:\s*([a-zA-Z0-9]+).*?(\d+\s*Hz),\s*([^,]+),.*?(\d+\s*kb/s)",
            line,
        )
        if m_aud:
            lang, codec, _, layout, br = m_aud.groups()
            audio_tracks.append(f"{lang} {codec.upper()} {layout.strip()} {br.strip()}")
            continue

        m_sub = re.search(r"Stream #0:\d+.*?\(([a-z]{2,3})\):\s*Subtitle:\s*([a-zA-Z0-9_]+)", line)
        if m_sub:
            lang, codec = m_sub.groups()
            subtitle_tracks.append(f"{lang} ({codec})")

    tags_count = 0
    has_cover = False
    try:
        v = MP4(str(mp4_path))
        if v.tags:
            tags_count = len(v.tags)
            has_cover = "covr" in v.tags
    except Exception:
        pass

    return {
        "file": mp4_path.name,
        "size_mb": round(mp4_path.stat().st_size / (1024**2), 1),
        "duration": duration,
        "video": video,
        "chapters": chapters,
        "audio_tracks": audio_tracks,
        "subtitle_tracks": subtitle_tracks,
        "tags_count": tags_count,
        "has_embedded_cover": has_cover,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python record-stored.py <movie.mp4> [handbrake_cli_path]")
        return 1
    mp4_path = Path(sys.argv[1])
    if not mp4_path.exists():
        print(f"MP4 not found: {mp4_path}")
        return 1
    hb = find_hb(sys.argv[2] if len(sys.argv) >= 3 else None)
    if not hb:
        print("HandBrakeCLI not found")
        return 1

    stored = scan_mp4(mp4_path, hb)
    json_path = mp4_path.with_suffix(".json")
    meta = json.loads(json_path.read_text(encoding="utf-8-sig")) if json_path.exists() else {}
    if "title" not in meta:
        meta["title"] = mp4_path.stem.replace("_", " ").title()
    meta["stored_mp4"] = stored
    json_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Recorded stored_mp4 for {mp4_path.name}: {stored['size_mb']} MB | "
        f"{len(stored['audio_tracks'])} audio | {len(stored['subtitle_tracks'])} subs | "
        f"{stored['chapters']} ch | cover={stored['has_embedded_cover']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
