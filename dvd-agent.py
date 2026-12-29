"""Headless metadata fetcher & optional local-LLM supervisor for dvd-to-mp4.

Uses free Wikipedia + Wikidata APIs (zero API keys) for metadata and poster
images. Optionally calls an OpenAI-compatible local endpoint configured in
config.json (or DVD_TO_MP4_LLM_ENDPOINT / DVD_TO_MP4_LLM_MODEL) for fuzzy
label disambiguation and one-line supervision notes. Works deterministically
with no LLM configured.

Subcommands:
    python dvd-agent.py fetch <SLUG> [--title "Exact Film Title (Year)"] [--force]
    python dvd-agent.py supervise <SLUG> --phase <rip|encode> --status <STATUS> [--detail "..."]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent


def load_config() -> dict:
    cfg_path = SCRIPT_DIR / "config.json"
    if cfg_path.exists():
        try:
            return json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    return {}


CFG = load_config()
ROOT = Path(os.environ.get("DVD_TO_MP4_ROOT") or CFG.get("root_dir") or SCRIPT_DIR)
RAW_DIR = ROOT / "raw"
MP4_DIR = ROOT / "mp4"
UA = "dvd-to-mp4/1.0 (local offline personal library)"
LLM_ENDPOINT = os.environ.get("DVD_TO_MP4_LLM_ENDPOINT") or CFG.get("llm_endpoint") or ""
LLM_MODEL = os.environ.get("DVD_TO_MP4_LLM_MODEL") or CFG.get("llm_model") or "default"


def http_json(url: str, payload: dict | None = None, timeout: int = 20, retries: int = 2) -> dict | list:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": UA}
    if data is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:
                wait = min(30, int(e.headers.get("Retry-After") or (5 * (attempt + 1))))
                time.sleep(wait)
                continue
            raise


def download_poster_jpeg(url: str, dest: Path, timeout: int = 25) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            blob = resp.read()
        if len(blob) < 2000:
            return False
        # Convert PNG/WebP-in-.jpg responses to true RGB JPEG when Pillow is available
        try:
            from PIL import Image

            with Image.open(io.BytesIO(blob)) as im:
                rgb = im.convert("RGB")
                rgb.save(dest, format="JPEG", quality=90)
                return True
        except ImportError:
            dest.write_bytes(blob)
            return True
    except Exception:
        return False


def ask_local_llm(system_prompt: str, user_prompt: str, max_tokens: int = 220) -> str | None:
    if not LLM_ENDPOINT:
        return None
    try:
        body = {
            "model": LLM_MODEL,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        res = http_json(LLM_ENDPOINT, payload=body, timeout=45)
        content = res["choices"][0]["message"]["content"]
        if content and content.strip():
            return content.strip()
    except Exception:
        pass
    return None


def parse_json_obj(text: str | None) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def read_disc_summary(slug: str) -> str:
    info_path = RAW_DIR / slug / "disc-info.txt"
    if not info_path.exists():
        return "(no disc-info.txt available)"
    lines = info_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    keep = [ln for ln in lines if re.match(r"^(CINFO:(2|32),|TINFO:0,(8|9|10),|SINFO:0,\d+,(1|2|4|6),)", ln)]
    return "\n".join(keep[:45]) if keep else "(disc-info.txt empty)"


def get_disc_runtime_minutes(slug: str) -> int | None:
    info_path = RAW_DIR / slug / "disc-info.txt"
    if not info_path.exists():
        return None
    txt = info_path.read_text(encoding="utf-8-sig", errors="replace")
    m = re.search(r'^TINFO:0,9,0,"(\d+):(\d+):(\d+)"', txt, re.M)
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return int(round(h * 60 + mi + s / 60))


def interpret_label(slug: str, disc_summary: str, title_override: str = "") -> dict:
    if title_override:
        ym = re.search(r"\((\d{4})\)", title_override)
        clean_q = re.sub(r"\(\d{4}\)", "", title_override).strip()
        return {"query": clean_q, "year_hint": ym.group(1) if ym else "", "keep_all_audio": False}
    clean_q = re.sub(
        r"\b(16X9|4X3|WS|FS|WIDESCREEN|FULLSCREEN|UNRATED|SE|CE|DC|EXTENDED|DISC\d+|D\d+)\b",
        " ",
        slug.replace("_", " "),
        flags=re.IGNORECASE,
    )
    clean_q = re.sub(r"\s+", " ", clean_q).strip()
    fallback = {"query": clean_q or slug.replace("_", " ").strip(), "year_hint": "", "keep_all_audio": False}
    reply = ask_local_llm(
        "You turn raw DVD volume labels into clean movie search queries. Return ONLY compact JSON.",
        f'Raw DVD label: "{slug}"\n'
        f"Disc metadata:\n{disc_summary}\n\n"
        'Return JSON: {"query": "Movie Title", "year_hint": "YYYY or empty", "keep_all_audio": true/false}. '
        "Set keep_all_audio=true ONLY for foreign-language, kung fu, martial arts, or anime films.",
        max_tokens=140,
    )
    obj = parse_json_obj(reply)
    if obj and obj.get("query"):
        return {
            "query": str(obj["query"]).strip(),
            "year_hint": str(obj.get("year_hint") or "").strip(),
            "keep_all_audio": bool(obj.get("keep_all_audio", False)),
        }
    return fallback


def wiki_search(query: str, year_hint: str = "") -> list[dict]:
    term = f"{query} {year_hint} film" if year_hint else f"{query} film"
    q = urllib.parse.quote(term.strip())
    url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={q}&srlimit=5&format=json"
    res = http_json(url)
    return res.get("query", {}).get("search", [])


def pick_wiki_title(slug: str, query: str, year_hint: str, disc_summary: str, hits: list[dict]) -> str | None:
    if not hits:
        return None
    listing = "\n".join(
        f"{i+1}. {h['title']} - {re.sub(r'<[^>]+>', '', h.get('snippet', ''))[:160]}"
        for i, h in enumerate(hits)
    )
    reply = ask_local_llm(
        "Pick the exact Wikipedia film article matching the DVD. Return ONLY JSON.",
        f'DVD label: "{slug}" | Parsed query: "{query}" | Year hint: "{year_hint}"\n'
        f"Disc info:\n{disc_summary}\n\n"
        f"Candidates:\n{listing}\n\n"
        'Return JSON: {"pick": <1-based integer or 0 if none match>, "reason": "short reason"}.',
        max_tokens=100,
    )
    obj = parse_json_obj(reply)
    if obj and isinstance(obj.get("pick"), int):
        idx = obj["pick"]
        if 1 <= idx <= len(hits):
            return hits[idx - 1]["title"]
        if idx == 0:
            return None
    q_words = set(re.findall(r"[a-z0-9]+", query.lower()))
    if year_hint:
        for h in hits:
            t_low = h["title"].lower()
            if year_hint in t_low and q_words.issubset(set(re.findall(r"[a-z0-9]+", t_low))):
                return h["title"]
    for h in hits:
        t_words = set(re.findall(r"[a-z0-9]+", h["title"].lower()))
        if q_words and q_words.issubset(t_words):
            return h["title"]
    return hits[0]["title"]


def get_wiki_intro_text(title: str) -> str:
    enc = urllib.parse.quote(title.replace(" ", "_"))
    url = (
        f"https://en.wikipedia.org/w/api.php?action=query&titles={enc}"
        "&prop=extracts&exintro=1&explaintext=1&redirects=1&format=json"
    )
    try:
        res = http_json(url)
        page = next(iter(res.get("query", {}).get("pages", {}).values()), {})
        txt = (page.get("extract") or "").strip()
        paras = [p.strip() for p in txt.split("\n") if p.strip()]
        return "\n\n".join(paras)
    except Exception:
        return ""


def get_wiki_summary_and_wikidata(title: str) -> tuple[dict, str | None, str | None]:
    enc = urllib.parse.quote(title.replace(" ", "_"))
    summary = http_json(f"https://en.wikipedia.org/api/rest_v1/page/summary/{enc}")
    intro_full = get_wiki_intro_text(title)
    if intro_full:
        summary["extract_full"] = intro_full
    props_url = (
        f"https://en.wikipedia.org/w/api.php?action=query&titles={enc}"
        "&prop=pageprops|images&ppprop=wikibase_item&imlimit=25&format=json"
    )
    props_res = http_json(props_url)
    page = next(iter(props_res.get("query", {}).get("pages", {}).values()), {})
    qid = page.get("pageprops", {}).get("wikibase_item")

    poster_file = None
    images = [im.get("title", "") for im in page.get("images", [])]
    stem_compact = re.sub(r"[^a-z0-9]", "", re.sub(r"\s*\([^)]*\)\s*", "", title).lower())
    bad_words = (
        "logo", "icon", "commons", "wikimedia", "flag", "star", "berlin", "carpet",
        "portrait", "award", "album", "soundtrack", "ambox", "edit", "festival",
        "cannes", "cropped",
    )
    candidates = [
        im for im in images
        if im.lower().endswith((".jpg", ".jpeg", ".png"))
        and not any(bad in im.lower() for bad in bad_words)
    ]
    for tier in (
        lambda low: any(k in low for k in ("poster", "movie", "film", "one_sheet")),
        lambda low: stem_compact[:10] in re.sub(r"[^a-z0-9]", "", low) and "cover" not in low,
        lambda low: "cover" in low,
    ):
        for im in candidates:
            if tier(im.lower()):
                poster_file = im
                break
        if poster_file:
            break
    return summary, qid, poster_file


def fetch_poster_url(wiki_image_title: str) -> str | None:
    enc = urllib.parse.quote(wiki_image_title)
    res = http_json(
        f"https://en.wikipedia.org/w/api.php?action=query&titles={enc}&prop=imageinfo&iiprop=url&format=json"
    )
    page = next(iter(res.get("query", {}).get("pages", {}).values()), {})
    ii = page.get("imageinfo") or []
    return ii[0].get("url") if ii else None


def resolve_wd_labels(qids: list[str]) -> dict[str, str]:
    clean = [q for q in dict.fromkeys(qids) if q]
    if not clean:
        return {}
    out: dict[str, str] = {}
    for i in range(0, len(clean), 40):
        chunk = "|".join(clean[i : i + 40])
        res = http_json(
            f"https://www.wikidata.org/w/api.php?action=wbgetentities&ids={chunk}&props=labels&languages=en&format=json"
        )
        for qid, ent in res.get("entities", {}).items():
            lbl = ent.get("labels", {}).get("en", {}).get("value")
            if lbl:
                out[qid] = lbl
    return out


def normalize_genre(raw: str) -> str:
    cleaned = re.sub(r"\s+film$", "", str(raw or "").strip(), flags=re.IGNORECASE).strip()
    return " ".join(w.capitalize() if not w.isupper() else w for w in cleaned.split())


def extract_wikidata(qid: str | None) -> dict:
    if not qid:
        return {}
    try:
        res = http_json(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json")
        claims = res["entities"][qid]["claims"]
    except Exception:
        return {}

    def str_val(prop: str) -> str:
        arr = claims.get(prop) or []
        if not arr:
            return ""
        dv = arr[0].get("mainsnak", {}).get("datavalue", {}).get("value")
        return str(dv) if dv is not None else ""

    def qid_vals(prop: str, limit: int = 8) -> list[str]:
        out = []
        for c in (claims.get(prop) or [])[:limit]:
            v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(v, dict) and v.get("id"):
                out.append(v["id"])
        return out

    date_raw = ""
    if claims.get("P577"):
        tv = claims["P577"][0].get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(tv, dict) and tv.get("time"):
            date_raw = tv["time"].lstrip("+")[:10]

    runtime_min = None
    if claims.get("P2047"):
        qv = claims["P2047"][0].get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(qv, dict) and qv.get("amount"):
            try:
                runtime_min = int(round(float(qv["amount"].lstrip("+"))))
            except Exception:
                pass

    dir_q = qid_vals("P57", 4)
    cast_q = qid_vals("P161", 7)
    genre_q = qid_vals("P136", 5)
    country_q = qid_vals("P495", 2)
    studio_q = qid_vals("P272", 2)
    mpa_q = qid_vals("P1657", 1)
    labels = resolve_wd_labels(dir_q + cast_q + genre_q + country_q + studio_q + mpa_q)
    raw_mpa = labels[mpa_q[0]] if mpa_q and mpa_q[0] in labels else ""
    mpa_clean = re.sub(r"^Rated\s+", "", raw_mpa, flags=re.IGNORECASE).strip()

    return {
        "imdb_id": str_val("P345"),
        "tmdb_id": str_val("P4947"),
        "mpa_rating": mpa_clean,
        "release_date": date_raw,
        "year": int(date_raw[:4]) if len(date_raw) >= 4 and date_raw[:4].isdigit() else None,
        "runtime_minutes_theatrical": runtime_min,
        "directors": [labels[q] for q in dir_q if q in labels],
        "cast": [{"name": labels[q]} for q in cast_q if q in labels],
        "genres": list(dict.fromkeys(normalize_genre(labels[q]) for q in genre_q if q in labels)),
        "country": ", ".join(labels[q] for q in country_q if q in labels),
        "studio": " / ".join(labels[q] for q in studio_q if q in labels),
    }


def write_nfo(slug: str, meta: dict) -> None:
    def esc(s: object) -> str:
        return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', "<movie>"]
    lines.append(f"  <title>{esc(meta.get('title'))}</title>")
    if meta.get("year"):
        lines.append(f"  <year>{esc(meta['year'])}</year>")
    if meta.get("release_date"):
        lines.append(f"  <premiered>{esc(meta['release_date'])}</premiered>")
    if meta.get("runtime_minutes_theatrical"):
        lines.append(f"  <runtime>{esc(meta['runtime_minutes_theatrical'])}</runtime>")
    if meta.get("mpa_rating"):
        lines.append(f"  <mpaa>{esc(meta['mpa_rating'])}</mpaa>")
    for d in meta.get("directors") or []:
        lines.append(f"  <director>{esc(d)}</director>")
    if meta.get("studio"):
        lines.append(f"  <studio>{esc(meta['studio'])}</studio>")
    if meta.get("country"):
        lines.append(f"  <country>{esc(meta['country'])}</country>")
    for g in meta.get("genres") or []:
        lines.append(f"  <genre>{esc(g)}</genre>")
    if meta.get("synopsis"):
        lines.append(f"  <plot>{esc(meta['synopsis'])}</plot>")
    elif meta.get("background"):
        lines.append(f"  <plot>{esc(meta['background'])}</plot>")
    if meta.get("background"):
        lines.append(f"  <background>{esc(meta['background'])}</background>")
    if meta.get("imdb_id"):
        lines.append(f'  <uniqueid type="imdb" default="true">{esc(meta["imdb_id"])}</uniqueid>')
    if meta.get("tmdb_id"):
        lines.append(f'  <uniqueid type="tmdb">{esc(meta["tmdb_id"])}</uniqueid>')
    for c in meta.get("cast") or []:
        name = c["name"] if isinstance(c, dict) else str(c)
        lines.append(f"  <actor><name>{esc(name)}</name></actor>")
    if meta.get("poster_file"):
        lines.append(f'  <thumb aspect="poster">{esc(meta["poster_file"])}</thumb>')
    lines.append("</movie>")
    (MP4_DIR / f"{slug}.nfo").write_text("\n".join(lines) + "\n", encoding="utf-8")


def refresh_views(event: str | None = None) -> None:
    cat = SCRIPT_DIR / "build-catalog.py"
    log = SCRIPT_DIR / "update-log.py"
    if cat.exists():
        subprocess.run([sys.executable, str(cat)], check=False)
    if log.exists():
        cmd = [sys.executable, str(log)]
        if event:
            cmd.extend(["--event", event])
        subprocess.run(cmd, check=False)


def cmd_fetch(slug: str, title_override: str = "", force: bool = False) -> int:
    MP4_DIR.mkdir(parents=True, exist_ok=True)
    json_path = MP4_DIR / f"{slug}.json"
    if json_path.exists() and not force:
        try:
            existing = json.loads(json_path.read_text(encoding="utf-8-sig"))
            if (existing.get("synopsis") or existing.get("background")) and (existing.get("imdb_id") or existing.get("poster_file")):
                print(f"SKIP fetch (already populated): {slug}")
                return 0
        except Exception:
            pass

    disc_summary = read_disc_summary(slug)
    parsed = interpret_label(slug, disc_summary, title_override=title_override)
    print(f"Parsed '{slug}' -> query='{parsed['query']}' year='{parsed['year_hint']}' keep_all_audio={parsed['keep_all_audio']}")

    hits = wiki_search(parsed["query"], year_hint=parsed["year_hint"])
    title = pick_wiki_title(slug, parsed["query"], parsed["year_hint"], disc_summary, hits)
    if not title:
        stub = {
            "title": parsed["query"],
            "keep_all_audio": parsed["keep_all_audio"],
            "metadata_status": "not_found_online",
        }
        if json_path.exists():
            old = json.loads(json_path.read_text(encoding="utf-8-sig"))
            old.update({k: v for k, v in stub.items() if k not in old or not old[k]})
            stub = old
        json_path.write_text(json.dumps(stub, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        refresh_views(f"AGENT  : No confident online match for {slug} (manual lookup needed).")
        return 0

    summary, qid, poster_wiki_title = get_wiki_summary_and_wikidata(title)
    wd = extract_wikidata(qid)
    clean_title = re.sub(r"\s*\([^)]*film\)\s*$", "", summary.get("title") or title, flags=re.IGNORECASE).strip()

    # Cross-check disc runtime against metadata to flag wrong remakes/sequels early
    disc_rt = get_disc_runtime_minutes(slug)
    meta_rt = wd.get("runtime_minutes_theatrical")
    rt_warning = ""
    if disc_rt and meta_rt and abs(disc_rt - meta_rt) > 8:
        rt_warning = f"RUNTIME MISMATCH (disc {disc_rt}m vs wiki {meta_rt}m)"
        print(f"WARN: {slug}: {rt_warning} — double-check match '{title}'!")

    poster_dest = MP4_DIR / f"{slug}-poster.jpg"
    poster_saved = False
    if poster_wiki_title and (force or not poster_dest.exists()):
        p_url = fetch_poster_url(poster_wiki_title)
        if p_url:
            poster_saved = download_poster_jpeg(p_url, poster_dest)
    elif poster_dest.exists():
        poster_saved = True

    meta = {
        "title": clean_title,
        "year": wd.get("year"),
        "mpa_rating": wd.get("mpa_rating") or "",
        "release_date": wd.get("release_date") or "",
        "runtime_minutes_theatrical": meta_rt,
        "directors": wd.get("directors") or [],
        "studio": wd.get("studio") or "",
        "country": wd.get("country") or "",
        "genres": wd.get("genres") or [],
        "cast": wd.get("cast") or [],
        "synopsis": "",
        "background": (summary.get("extract_full") or summary.get("extract") or "").strip(),
        "imdb_id": wd.get("imdb_id") or "",
        "tmdb_id": wd.get("tmdb_id") or "",
        "keep_all_audio": parsed["keep_all_audio"] or any(
            g.lower() in ("martial arts", "wuxia", "anime") for g in (wd.get("genres") or [])
        ),
        "poster_file": poster_dest.name if poster_saved else "",
        "metadata_source": f"wikipedia:{title}" + (f" / wikidata:{qid}" if qid else ""),
    }

    if json_path.exists():
        try:
            old = json.loads(json_path.read_text(encoding="utf-8-sig"))
            for k in ("stored_mp4", "synopsis", "keep_back_cover", "back_cover_file"):
                if old.get(k):
                    meta[k] = old[k]
        except Exception:
            pass

    json_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    write_nfo(slug, meta)
    art_note = "poster OK" if poster_saved else "no poster"
    warn_suffix = f" | {rt_warning}" if rt_warning else ""
    refresh_views(
        f"AGENT  : Auto-fetched {slug} -> '{clean_title}' ({meta.get('year') or '?'}) "
        f"| IMDb {meta['imdb_id'] or 'n/a'} | {art_note}{warn_suffix}"
    )
    print(f"Fetched {slug}: {clean_title} ({meta.get('year')}) | poster={poster_saved} | imdb={meta['imdb_id']}")
    return 0


def cmd_supervise(slug: str, phase: str, status: str, detail: str) -> int:
    json_path = MP4_DIR / f"{slug}.json"
    meta = json.loads(json_path.read_text(encoding="utf-8-sig")) if json_path.exists() else {}
    stored = meta.get("stored_mp4") or {}
    context = {
        "slug": slug,
        "phase": phase,
        "status": status,
        "detail": detail,
        "stored_mp4": stored,
        "has_poster": bool(meta.get("poster_file")),
        "imdb_id": meta.get("imdb_id") or "",
    }
    verdict = ask_local_llm(
        "You supervise a local automated DVD rip/encode pipeline. Give ONE crisp, factual sentence (<= 22 words) summarizing the outcome and any action needed. No hype or markdown.",
        json.dumps(context, ensure_ascii=False),
        max_tokens=80,
    )
    if not verdict:
        verdict = f"{phase.upper()} {status} for {slug}: {detail}"
    else:
        verdict = verdict.splitlines()[0].strip()
    refresh_views(f"SUPERV : [{slug}/{phase}] {verdict}")
    print(verdict)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("slug")
    p_fetch.add_argument("--title", default="", help="Override disc label with exact title (optional '(YYYY)')")
    p_fetch.add_argument("--force", action="store_true")

    p_sup = sub.add_parser("supervise")
    p_sup.add_argument("slug")
    p_sup.add_argument("--phase", required=True)
    p_sup.add_argument("--status", required=True)
    p_sup.add_argument("--detail", default="")

    args = parser.parse_args()
    if args.cmd == "fetch":
        return cmd_fetch(args.slug, title_override=args.title, force=args.force)
    return cmd_supervise(args.slug, args.phase, args.status, args.detail)


if __name__ == "__main__":
    raise SystemExit(main())
