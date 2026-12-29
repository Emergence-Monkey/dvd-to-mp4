"""Embed metadata JSON and poster JPEG/PNG into an MP4 file using mutagen.

Usage:
    python tag-mp4.py <movie.mp4> <metadata.json> [poster.jpg]
"""

from __future__ import annotations

import json
import plistlib
import sys
from pathlib import Path

from mutagen.mp4 import MP4, MP4Cover


def build_itunmovi(meta: dict) -> bytes:
    payload: dict = {}
    directors = meta.get("directors") or ([meta["director"]] if meta.get("director") else [])
    if directors:
        payload["directors"] = [{"name": d} for d in directors]
    cast = meta.get("cast") or []
    if cast:
        payload["cast"] = [{"name": c["name"] if isinstance(c, dict) else str(c)} for c in cast]
    if meta.get("studio"):
        payload["studio"] = meta["studio"]
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def tag_mp4(mp4_path: Path, meta_path: Path, poster_path: Path | None = None) -> None:
    meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    video = MP4(str(mp4_path))
    if video.tags is None:
        video.add_tags()

    title = meta.get("title")
    if title:
        video.tags["\xa9nam"] = [title]
    if meta.get("release_date"):
        video.tags["\xa9day"] = [str(meta["release_date"])]
    elif meta.get("year"):
        video.tags["\xa9day"] = [str(meta["year"])]

    directors = meta.get("directors") or ([meta["director"]] if meta.get("director") else [])
    if directors:
        video.tags["\xa9ART"] = [", ".join(directors)]

    genres = meta.get("genres") or []
    if genres:
        video.tags["\xa9gen"] = [", ".join(genres)]

    synopsis = meta.get("synopsis") or meta.get("plot") or meta.get("background") or ""
    if synopsis:
        video.tags["desc"] = [synopsis[:250]]
        video.tags["ldes"] = [synopsis]

    background = (meta.get("background") or "").strip()
    if background:
        video.tags["----:com.apple.iTunes:BACKGROUND"] = [background.encode("utf-8")]

    video.tags["stik"] = [9]  # Movie
    if meta.get("studio"):
        video.tags["\xa9pub"] = [meta["studio"]]

    ids = []
    if meta.get("imdb_id"):
        ids.append(f"IMDb: {meta['imdb_id']}")
    if meta.get("tmdb_id"):
        ids.append(f"TMDb: {meta['tmdb_id']}")
    if meta.get("original_title"):
        ids.append(f"Original: {meta['original_title']}")
    if ids:
        video.tags["\xa9cmt"] = [" | ".join(ids)]

    itunmovi = build_itunmovi(meta)
    if itunmovi:
        video.tags["----:com.apple.iTunes:iTunMOVI"] = [itunmovi]

    if poster_path and poster_path.exists():
        img_bytes = poster_path.read_bytes()
        img_fmt = (
            MP4Cover.FORMAT_PNG
            if poster_path.suffix.lower() == ".png" or img_bytes[:8] == b"\x89PNG\r\n\x1a\n"
            else MP4Cover.FORMAT_JPEG
        )
        video.tags["covr"] = [MP4Cover(img_bytes, imageformat=img_fmt)]

    video.save()
    print(f"Tagged {mp4_path.name} ({len(video.tags)} atoms)")


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: python tag-mp4.py <movie.mp4> <metadata.json> [poster.jpg]")
        return 1
    mp4_path = Path(sys.argv[1])
    meta_path = Path(sys.argv[2])
    poster_path = Path(sys.argv[3]) if len(sys.argv) >= 4 else None
    tag_mp4(mp4_path, meta_path, poster_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
