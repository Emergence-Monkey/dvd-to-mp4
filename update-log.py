"""Maintain a plain-text Robocopy-style operational log (pipeline-log.txt).

Updates the live header, summary totals, and aligned per-disc table while
preserving an append-only event journal below the divider.

Usage:
    python update-log.py
    python update-log.py --event "Tagged MY_MOVIE.mp4"
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent


def load_root() -> Path:
    if os.environ.get("DVD_TO_MP4_ROOT"):
        return Path(os.environ["DVD_TO_MP4_ROOT"])
    cfg = SCRIPT_DIR / "config.json"
    if cfg.exists():
        try:
            root_val = json.loads(cfg.read_text(encoding="utf-8-sig")).get("root_dir")
            if root_val:
                return Path(root_val)
        except Exception:
            pass
    return SCRIPT_DIR


ROOT = load_root()
RAW_DIR = ROOT / "raw"
MP4_DIR = ROOT / "mp4"
RIP_LOG = ROOT / "rip-log.csv"
ENCODE_LOG = ROOT / "encode-log.csv"
TXT_LOG = ROOT / "pipeline-log.txt"
EVENTS_FILE = ROOT / "pipeline-events.log"


def load_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except Exception:
        return []


def collect_slugs() -> list[str]:
    slugs: set[str] = set()
    if MP4_DIR.exists():
        for p in MP4_DIR.iterdir():
            if p.suffix.lower() in (".mp4", ".json"):
                slugs.add(p.stem)
    if RAW_DIR.exists():
        for d in RAW_DIR.iterdir():
            if d.is_dir() and not d.name.startswith("_") and any(d.iterdir()):
                slugs.add(d.name)
    return sorted(slugs)


def append_event(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with EVENTS_FILE.open("a", encoding="utf-8") as f:
        f.write(f"[{ts}] {msg}\n")


def build_txt_log() -> None:
    rip_rows = load_csv(RIP_LOG)
    enc_rows = load_csv(ENCODE_LOG)

    rip_by_slug = {(r.get("DiscLabel") or "").strip(): r for r in rip_rows if (r.get("DiscLabel") or "").strip()}
    enc_by_slug = {Path((r.get("Output") or "").strip()).stem: r for r in enc_rows if (r.get("Output") or "").strip()}

    slugs = collect_slugs()
    total_raw_gb = 0.0
    total_mp4_mb = 0.0
    ripped_ok = encoded_ok = tagged_ok = failed_cnt = 0

    rows_text: list[str] = []
    for slug in slugs:
        meta_path = MP4_DIR / f"{slug}.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig")) if meta_path.exists() else {}
        mp4_path = MP4_DIR / f"{slug}.mp4"
        raw_dir = RAW_DIR / slug
        mkvs = sorted(raw_dir.glob("*.mkv")) if raw_dir.exists() else []
        rip_done = (raw_dir / ".rip-complete").exists()
        raw_gb = sum(f.stat().st_size for f in mkvs) / (1024**3) if mkvs else 0.0
        mp4_mb = mp4_path.stat().st_size / (1024**2) if mp4_path.exists() else 0.0

        rrow = rip_by_slug.get(slug, {})
        erow = enc_by_slug.get(slug, {})
        rstatus = (rrow.get("Status") or "").strip()
        estatus = (erow.get("Status") or "").strip()

        if "FAILED" in rstatus or "FAILED" in estatus:
            status = "FAILED"
            failed_cnt += 1
        elif estatus == "OK" and meta_path.exists():
            status = "DONE+TAG"
            ripped_ok += 1
            encoded_ok += 1
            tagged_ok += 1
        elif estatus == "OK":
            status = "ENCODED"
            ripped_ok += 1
            encoded_ok += 1
        elif mp4_path.exists():
            status = "ENCODING"
            if rip_done or rstatus == "OK":
                ripped_ok += 1
        elif rip_done or rstatus == "OK":
            status = "RIPPED"
            ripped_ok += 1
        elif mkvs:
            status = "RIPPING"
        else:
            status = "STAGED"

        total_raw_gb += raw_gb
        if estatus == "OK":
            total_mp4_mb += mp4_mb

        ts_short = ""
        if erow.get("Timestamp"):
            ts_short = erow["Timestamp"].split(" ")[-1]
        elif rrow.get("Timestamp"):
            ts_short = rrow["Timestamp"].split(" ")[-1]
        elif mkvs:
            ts_short = datetime.fromtimestamp(mkvs[0].stat().st_mtime).strftime("%H:%M:%S")

        mins = erow.get("Minutes") or "---"
        notes_parts: list[str] = []
        if meta.get("mpa_rating"):
            notes_parts.append(str(meta["mpa_rating"]))
        stored = meta.get("stored_mp4") or {}
        if stored:
            if stored.get("chapters"):
                notes_parts.append(f"{stored['chapters']} ch")
            notes_parts.append(f"{len(stored.get('audio_tracks') or [])} aud")
            notes_parts.append(f"{len(stored.get('subtitle_tracks') or [])} sub")
            if stored.get("has_embedded_cover"):
                notes_parts.append("art")
        if estatus == "OK" and raw_gb > 0:
            notes_parts.append(f"{(mp4_mb / (raw_gb * 1024)) * 100:.0f}% of raw")
        if rstatus and "FAILED" in rstatus:
            notes_parts.append(rstatus)
        if estatus and "FAILED" in estatus:
            notes_parts.append(estatus)

        raw_str = f"{raw_gb:6.2f}" if raw_gb > 0 else "   ---"
        mp4_str = f"{mp4_mb:7.1f}" if mp4_mb > 0 else "    ---"
        notes = " | ".join(notes_parts) if notes_parts else "-"
        rows_text.append(f"  {status:<9} {ts_short:<8}  {slug[:34].ljust(34)}  {raw_str}  {mp4_str}  {str(mins):>5}  {notes}")

    now_str = datetime.now().strftime("%Y-%m-%d %I:%M:%S %p")
    sep = "-" * 112
    thick = "=" * 112
    events_text = EVENTS_FILE.read_text(encoding="utf-8-sig").strip() if EVENTS_FILE.exists() else ""

    lines = [
        thick,
        "   dvd-to-mp4 PIPELINE LOG",
        thick,
        f"   Updated    : {now_str}",
        f"   Root       : {ROOT}",
        f"   Catalog    : {ROOT / 'catalog.html'}",
        f"   Profile    : HandBrakeCLI Fast 480p30 (-q 23) | EN: Track 1 only | Foreign: all non-commentary | Subs passthru",
        sep,
        f"   SUMMARY    : {len(slugs)} tracked | {ripped_ok} ripped | {encoded_ok} encoded | {tagged_ok} tagged | {failed_cnt} failed",
        f"   FOOTPRINT  : Raw staged = {total_raw_gb:.2f} GB | Completed MP4 = {total_mp4_mb:.1f} MB ({total_mp4_mb/1024:.2f} GB)",
        sep,
        "  STATUS    TIME      DISC                                RAW GB   MP4 MB    MIN  NOTES",
        "  " + "-" * 108,
        *rows_text,
        sep,
        "   CHRONOLOGICAL EVENT JOURNAL  (newest at bottom)",
        sep,
        events_text if events_text else "  (no events recorded yet)",
        thick,
        "",
    ]
    TXT_LOG.write_text("\n".join(lines), encoding="utf-8")
    print(f"Updated {TXT_LOG} ({len(slugs)} discs)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", help="Append a timestamped event message before refreshing")
    args = parser.parse_args()
    if args.event:
        append_event(args.event)
    build_txt_log()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
