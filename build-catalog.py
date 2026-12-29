"""Build an offline-friendly HTML DVD Card Catalog from mp4/ and raw/.

Writes <root>/catalog.html with uniform 2:3 letterboxed cover art framing,
spoiler-free plot synopsis, Wikipedia background history, and actual stored
MP4 stream specs.
"""

from __future__ import annotations

import csv
import html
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
OUT_HTML = ROOT / "catalog.html"


def esc(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def load_csv_map(path: Path, key_col: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    if not path.exists():
        return out
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                key = (row.get(key_col) or "").strip()
                if key:
                    out[key] = row
    except Exception:
        pass
    return out


def find_art(slug: str, candidates: list[str]) -> str | None:
    for suffix in candidates:
        p = MP4_DIR / f"{slug}{suffix}"
        if p.exists() and p.stat().st_size > 0:
            return f"mp4/{p.name}"
    return None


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


def build_card(slug: str) -> str:
    meta_path = MP4_DIR / f"{slug}.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8-sig")) if meta_path.exists() else {}

    mp4_path = MP4_DIR / f"{slug}.mp4"
    raw_folder = RAW_DIR / slug
    raw_mkvs = sorted(raw_folder.glob("*.mkv")) if raw_folder.exists() else []
    rip_done = (raw_folder / ".rip-complete").exists()
    raw_gb = round(sum(f.stat().st_size for f in raw_mkvs) / (1024**3), 2) if raw_mkvs else 0.0
    mp4_mb = round(mp4_path.stat().st_size / (1024**2), 1) if mp4_path.exists() else 0.0

    front_src = meta.get("poster_file")
    if front_src and (MP4_DIR / front_src).exists():
        front_rel = f"mp4/{front_src}"
    else:
        front_rel = find_art(slug, ["-poster.jpg", "-poster.png", "-front.jpg", "-front.png", ".jpg"])

    back_src = meta.get("back_cover_file")
    if back_src and (MP4_DIR / back_src).exists():
        back_rel = f"mp4/{back_src}"
    else:
        back_rel = find_art(slug, ["-back.jpg", "-back.png", "-rear.jpg", "-rear.png"])

    title = meta.get("title") or slug.replace("_", " ").title()
    year = meta.get("year") or ""
    mpa = meta.get("mpa_rating") or ""
    orig = meta.get("original_title") or ""
    director = ", ".join(meta.get("directors") or ([meta["director"]] if meta.get("director") else []))
    studio = meta.get("studio") or ""
    genres = meta.get("genres") or []
    cast_raw = meta.get("cast") or []
    cast_names = [
        f"{c['name']} ({c['role']})" if isinstance(c, dict) and c.get("role") else (c["name"] if isinstance(c, dict) else str(c))
        for c in cast_raw
    ]
    synopsis = meta.get("synopsis") or ""
    background = meta.get("background") or ""
    synopsis_html = (
        f'<p class="synopsis">{esc(synopsis)}</p>'
        if synopsis
        else '<p class="synopsis muted">Plot synopsis pending.</p>'
    )
    background_html = (
        f'<p class="background"><span class="bg-lbl">HISTORY</span> {esc(background)}</p>'
        if background
        else ""
    )
    imdb_id = meta.get("imdb_id") or ""
    tmdb_id = meta.get("tmdb_id") or ""
    runtime = meta.get("runtime_rip") or (f"{meta['runtime_minutes_theatrical']} min" if meta.get("runtime_minutes_theatrical") else "")

    stored = meta.get("stored_mp4") or {}
    audio_tracks = stored.get("audio_tracks") or []
    sub_tracks = stored.get("subtitle_tracks") or []
    chapters = stored.get("chapters")
    runtime = stored.get("duration") or runtime
    stored_video = stored.get("video") or ""
    stored_tags = stored.get("tags_count") or 0
    stored_cover = bool(stored.get("has_embedded_cover"))

    badges = []
    if mpa:
        badges.append(f'<span class="badge rating">{esc(mpa)}</span>')
    if mp4_path.exists() and meta_path.exists():
        badges.append('<span class="badge ok">ENCODED &amp; TAGGED</span>')
    elif mp4_path.exists():
        badges.append('<span class="badge info">ENCODED</span>')
    elif rip_done:
        badges.append('<span class="badge warn">RIPPED · QUEUED</span>')
    elif raw_mkvs:
        badges.append('<span class="badge active">RIPPING</span>')
    else:
        badges.append('<span class="badge muted">STAGED</span>')

    keep_back = bool(meta.get("keep_back_cover"))
    show_back = bool(back_rel) or keep_back
    if not front_rel:
        badges.append('<span class="badge subtle">POSTER NEEDED</span>')

    front_html = (
        f'<img src="{esc(front_rel)}" alt="Front cover: {esc(title)}" loading="lazy">'
        if front_rel
        else '<div class="no-art">FRONT COVER<br><span>Pending lookup</span></div>'
    )
    back_html = (
        f'<img src="{esc(back_rel)}" alt="Back cover: {esc(title)}" loading="lazy">'
        if back_rel
        else '<div class="no-art">BACK COVER<br><span>Not found online</span></div>'
    )

    genre_pills = "".join(f'<span class="pill">{esc(g)}</span>' for g in genres)
    id_links = []
    if imdb_id:
        id_links.append(f'<a href="https://www.imdb.com/title/{esc(imdb_id)}/" target="_blank">IMDb {esc(imdb_id)}</a>')
    if tmdb_id:
        id_links.append(f'<a href="https://www.themoviedb.org/movie/{esc(tmdb_id)}" target="_blank">TMDb {esc(tmdb_id)}</a>')

    spec_items = []
    if stored:
        spec_items.append(f"<b>Stored MP4:</b> {mp4_mb:.1f} MB")
        if stored_video:
            spec_items.append(f"<b>Video:</b> {esc(stored_video)}")
        if runtime:
            spec_items.append(f"<b>Runtime:</b> {esc(runtime)}")
        if chapters:
            spec_items.append(f"<b>Chapters:</b> {esc(chapters)}")
        spec_items.append(f"<b>Audio ({len(audio_tracks)}):</b> {esc(' · '.join(audio_tracks)) if audio_tracks else 'none'}")
        spec_items.append(f"<b>Subs ({len(sub_tracks)}):</b> {esc(' · '.join(sub_tracks)) if sub_tracks else 'none'}")
        spec_items.append(f"<b>Tags:</b> {stored_tags} atoms · cover {'embedded' if stored_cover else 'missing'}")
        if raw_mkvs:
            spec_items.append(f"<span class='muted'>Raw staging: {raw_gb:.2f} GB</span>")
    else:
        if runtime:
            spec_items.append(f"<b>Runtime:</b> {esc(runtime)}")
        if raw_mkvs:
            spec_items.append(f"<b>Raw staging:</b> {raw_gb:.2f} GB ({len(raw_mkvs)} file{'s' if len(raw_mkvs)!=1 else ''})")
        if mp4_path.exists():
            spec_items.append(f"<b>MP4:</b> {mp4_mb:.1f} MB")

    meta_lines = []
    if director:
        meta_lines.append(f"<div><span class='lbl'>Director</span>{esc(director)}</div>")
    if studio:
        meta_lines.append(f"<div><span class='lbl'>Studio</span>{esc(studio)}</div>")
    if cast_names:
        meta_lines.append(f"<div><span class='lbl'>Cast</span>{esc(', '.join(cast_names[:6]))}</div>")

    if show_back:
        covers_html = f"""<div class="covers">
        <figure class="cover-box">{front_html}<figcaption>FRONT</figcaption></figure>
        <figure class="cover-box">{back_html}<figcaption>BACK</figcaption></figure>
      </div>"""
    else:
        covers_html = f"""<div class="covers single">
        <figure class="cover-box">{front_html}<figcaption>POSTER</figcaption></figure>
      </div>"""

    return f"""
    <article class="card{' card-single' if not show_back else ''}">
      {covers_html}
      <div class="body">
        <div class="head">
          <div>
            <h2>{esc(title)}{f' <span class="year">({esc(year)})</span>' if year else ''}</h2>
            {f'<div class="orig">{esc(orig)}</div>' if orig else ''}
          </div>
          <div class="badges">{' '.join(badges)}</div>
        </div>
        {f'<div class="pills">{genre_pills}</div>' if genre_pills else ''}
        {synopsis_html}
        {background_html}
        <div class="meta-grid">{''.join(meta_lines)}</div>
        <div class="specs">{' &nbsp;|&nbsp; '.join(spec_items) if spec_items else '<span class="muted">Waiting for rip/scan details…</span>'}</div>
        <div class="foot">
          <span class="slug"><code>{esc(slug)}</code></span>
          <span class="links">{' · '.join(id_links)}</span>
        </div>
      </div>
    </article>
    """


def main() -> None:
    slugs = collect_slugs()
    cards = [build_card(s) for s in slugs]
    updated = datetime.now().strftime("%Y-%m-%d %I:%M:%S %p")

    html_doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>dvd-to-mp4 Library Catalog</title>
<style>
  :root {{
    --bg-well: #0E0906;
    --bg: #17100B;
    --panel: #231912;
    --elevated: #2D221A;
    --line: #382C23;
    --focus: #76563B;
    --text: #EFE6D8;
    --muted: #B7AA9A;
    --dim: #837668;
    --accent: #E67A2E;
    --ok: #52B758;
    --warn: #E5B567;
    --seal: #9E1B32;
    --seal-edge: #E8647B;
    --teal: #68ABA5;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px;
    background: var(--bg); color: var(--text);
    font: 13px/1.5 ui-monospace, "Cascadia Mono", Consolas, monospace;
    font-variant-numeric: tabular-nums;
  }}
  header {{
    display: flex; justify-content: space-between; align-items: baseline;
    flex-wrap: wrap; gap: 12px; margin-bottom: 20px; padding-bottom: 12px;
    border-bottom: 2px solid var(--seal);
  }}
  h1 {{ margin: 0; font-size: 18px; letter-spacing: .02em; }}
  .sub {{ color: var(--muted); font-size: 11px; }}
  .list {{ display: grid; gap: 16px; max-width: 1180px; margin: 0 auto; }}
  .card {{
    display: grid; grid-template-columns: 330px 1fr; gap: 18px;
    background: var(--panel); border: 1px solid var(--line);
    border-radius: 8px; padding: 16px;
    box-shadow: 2px 2px 0px var(--bg-well);
  }}
  .card.card-single {{ grid-template-columns: 165px 1fr; }}
  .covers {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; align-content: start; }}
  .covers.single {{ grid-template-columns: 1fr; }}
  .cover-box {{ margin: 0; display: flex; flex-direction: column; gap: 5px; }}
  .cover-box img {{
    width: 100%; aspect-ratio: 2/3; object-fit: contain;
    border-radius: 4px; border: 1px solid var(--line); background: var(--bg-well);
  }}
  .no-art {{
    width: 100%; aspect-ratio: 2/3; border-radius: 4px;
    border: 1px dashed var(--focus); background: var(--bg); color: var(--dim);
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center; padding: 10px; font-weight: 600; font-size: 10px; letter-spacing: .04em;
  }}
  .no-art span {{ font-weight: 400; font-size: 10px; margin-top: 6px; opacity: .85; }}
  figcaption {{ text-align: center; font-size: 10px; letter-spacing: .08em; color: var(--dim); }}
  .body {{ display: flex; flex-direction: column; gap: 10px; min-width: 0; }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }}
  h2 {{ margin: 0; font-size: 16px; }}
  .year {{ color: var(--muted); font-weight: 400; }}
  .orig {{ color: var(--dim); font-size: 11px; margin-top: 2px; }}
  .badges {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .badge {{
    font-size: 10px; font-weight: 700; letter-spacing: .05em;
    padding: 2px 8px; border-radius: 4px; border: 1px solid var(--line);
  }}
  .badge.ok {{ background: rgba(82,183,88,.16); border-color: var(--ok); color: var(--ok); }}
  .badge.rating {{ background: rgba(158,27,50,.22); border-color: var(--seal-edge); color: #EFE6D8; font-weight: 800; }}
  .badge.info {{ background: rgba(104,171,165,.16); border-color: var(--teal); color: var(--teal); }}
  .badge.warn {{ background: rgba(229,181,103,.16); border-color: var(--warn); color: var(--warn); }}
  .badge.active {{ background: rgba(230,122,46,.16); border-color: var(--accent); color: var(--accent); }}
  .badge.muted, .badge.subtle {{ color: var(--dim); background: rgba(239,230,216,.05); border-color: var(--line); }}
  .pills {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .pill {{ font-size: 10px; padding: 2px 8px; border-radius: 4px; background: var(--elevated); border: 1px solid var(--line); color: var(--muted); }}
  .synopsis {{ margin: 0; color: var(--text); font-size: 12px; line-height: 1.55; }}
  .synopsis.muted {{ color: var(--dim); font-style: italic; }}
  .background {{ margin: 0; color: var(--muted); font-size: 11px; line-height: 1.5; padding: 6px 9px; background: var(--bg); border-left: 2px solid var(--focus); border-radius: 3px; white-space: pre-line; }}
  .bg-lbl {{ color: var(--dim); font-weight: 700; font-size: 9px; letter-spacing: .08em; margin-right: 6px; }}
  .meta-grid {{ display: grid; gap: 3px; font-size: 11px; color: var(--muted); }}
  .lbl {{ display: inline-block; width: 76px; color: var(--dim); font-weight: 700; }}
  .specs {{
    font-size: 11px; color: var(--muted); padding: 8px 10px;
    background: var(--bg); border-radius: 6px; border: 1px solid var(--line);
  }}
  .foot {{
    margin-top: auto; display: flex; justify-content: space-between; align-items: center;
    flex-wrap: wrap; gap: 8px; font-size: 11px; color: var(--dim);
  }}
  .links a {{ color: var(--accent); text-decoration: none; margin-left: 8px; }}
  .links a:hover {{ text-decoration: underline; }}
  @media (max-width: 780px) {{
    .card, .card.card-single {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<header>
  <div>
    <h1>dvd-to-mp4 Library Catalog</h1>
    <div class="sub">{len(slugs)} disc(s) tracked · Auto-refreshes every 30s · Uniform 2:3 letterboxed framing (zero crop/distortion).</div>
  </div>
  <div class="sub">Updated: {esc(updated)}</div>
</header>
<main class="list">
  {''.join(cards) if cards else '<p class="sub">No discs yet.</p>'}
</main>
</body>
</html>
"""
    OUT_HTML.write_text(html_doc, encoding="utf-8")
    print(f"Wrote {OUT_HTML} ({len(slugs)} cards)")


if __name__ == "__main__":
    main()
