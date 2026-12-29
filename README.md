# dvd-to-mp4

Hands-off Windows DVD digitization pipeline built on **MakeMKV** and **HandBrakeCLI**. Drop a disc in, close the tray, wait for the spoken cue, and swap the next one.

Tested across 70+ mixed commercial DVDs (Hollywood widescreen/fullscreen pairs, foreign/kung fu discs, double features, scratched discs, and bad mastering labels). Output targets ~700 MB per movie at 480p H.264 `.mp4`, sized cleanly for handhelds like the Anbernic RG34XX or an offline family library.

## What it does

- **Continuous watch & rip (`rip-watcher.ps1`):** detects inserted DVDs by MakeMKV TOC (`CINFO:32` / `CINFO:2`) with Windows GUID-volume fallback (works even when a USB drive has no drive letter), picks the widescreen main feature over fullscreen/bonus tracks, rips to `raw\<SLUG>\`, ejects via Win32 `IOCTL_STORAGE_EJECT_MEDIA`, speaks a completion cue, and chains encoding immediately.
- **Double features (`rip-all-titles.ps1`):** rips all titles `>= 40 min` in a single pass with zero mid-disc ejection.
- **Smart encode (`encode-batch.ps1`):** HandBrakeCLI `Fast 480p30`, RF `23`, chapter markers, soft-passthrough subtitles (never burned), AAC 128 kbps.
  - English-native discs keep **only Track 1 non-commentary English**.
  - Foreign / martial arts discs keep **all non-commentary audio tracks** (original + dub).
- **Zero-key metadata & art (`dvd-agent.py`, `tag-mp4.py`, `record-stored.py`):** pulls Wikipedia lead history + Wikidata IDs/ratings/cast/genres + theatrical poster JPEGs (converting PNG-in-`.jpg` cleanly when Pillow is installed), embeds MP4 atoms (including `----:com.apple.iTunes:BACKGROUND`), and scans the finished MP4 so `catalog.html` records what is actually stored. Optional OpenAI-compatible local LLM endpoint for fuzzy disambiguation; works deterministically with zero LLM.
- **Offline views (`build-catalog.py`, `update-log.py`):** auto-refreshing `catalog.html` (uniform 2:3 `object-fit: contain` framing, spoiler-free plot + multi-paragraph history) and a Robocopy-style plain-text `pipeline-log.txt`.
- **Safe raw cleanup (`tidy-raw.ps1`):** dry-run by default; `-Execute` deletes raw `.mkv` files only when both `.rip-complete` and a finished `mp4\<SLUG>.mp4` (`> 100 MB`) exist. All audit metadata stays intact.
- **Event wakeup sentinel (`wait-rip-event.ps1`):** lightweight script that exits when `live-rip.json` starts a new slug or `rip-log.csv` grows, useful for waking an agent or supervisor without polling the drive.

## Prerequisites (Windows)

- **PowerShell 5.1+**
- **MakeMKV** (`makemkvcon64.exe`, free for DVDs during beta)
- **HandBrakeCLI** (`winget install HandBrake.HandBrake.CLI`)
- **Python 3.10+** with `pip install -r requirements.txt` (`mutagen`, `Pillow`)
- **Optional TTS voice cues:** any local CLI that accepts text as its final argument (for example [Kyutai Pocket TTS](https://huggingface.co/kyutai/pocket-tts), CPU-only, MIT code / CC-BY-4.0 weights; custom synthetic anchors can be generated with [Parler-TTS](https://github.com/huggingface/parler-tts), Apache 2.0).

## Quick start

```powershell
# 1. Install Python dependencies
pip install -r requirements.txt

# 2. Optional: copy config.example.json -> config.json to set a TTS command or local LLM endpoint
Copy-Item config.example.json config.json

# 3. Run the continuous watcher (or double-click Start-Pipeline.cmd)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\rip-watcher.ps1
```

Useful standalone commands:

```powershell
# Rip a single disc and exit
.\rip-watcher.ps1 -Once

# Rip all feature-length titles on a double-feature DVD without ejecting in between
.\rip-all-titles.ps1 -Slug "MY_DOUBLE_FEATURE" -VoiceTitle "Movie One and Movie Two"

# Encode a specific folder under raw\
.\encode-batch.ps1 -OnlyFolder MY_MOVIE

# Preview / delete verified finished raw MKVs (keeps all JSON/NFO/posters/logs)
.\tidy-raw.ps1
.\tidy-raw.ps1 -Execute

# Manually fetch or re-fetch metadata (override a bad disc volume label with --title)
python .\dvd-agent.py fetch MY_MOVIE --title "Exact Film Title (1994)" --force
```

## Configuration (`config.json`, optional)

All scripts default to the repository directory (override with `DVD_TO_MP4_ROOT`). Optional `config.json` keys:

| Key | Purpose | Default |
| --- | --- | --- |
| `root_dir` | Base directory containing `raw/` and `mp4/` | Script directory |
| `makemkv_path` | Path to `makemkvcon64.exe` | `C:\Program Files (x86)\MakeMKV\makemkvcon64.exe` |
| `min_feature_seconds` | Main-feature floor (`2400` = 40 min) | `2400` |
| `tts_command` | Optional CLI executable for spoken disc-swap cues | `""` (beep + toast only) |
| `tts_args_prefix` | Optional fixed flags passed before the spoken message | `[]` |
| `llm_endpoint` | Optional OpenAI-compatible `/v1/chat/completions` URL | `""` (deterministic mode) |
| `llm_model` | Model name sent to `llm_endpoint` | `""` |

## Hard-won quirks baked into these scripts

- **Widescreen vs. fullscreen DVDs:** when a disc carries both `16:9` and `4:3` versions within 5 minutes of max length, `Select-BestTitleId` picks `16:9`; fullscreen-only discs are kept.
- **Volume-label traps:** Windows often caches the previous disc's label right after eject. `rip-watcher.ps1` reads live MakeMKV TOC (`CINFO:32` / `CINFO:2`) first and skips stale matches if the scan fails.
- **No-letter USB drives:** Windows may mount a USB DVD drive only as `\\?\Volume{GUID}`. Ejection falls back to `IOCTL_STORAGE_EJECT_MEDIA` on `\\.\CdRom0`.
- **Damaged discs (`MEDIUM ERROR`):** skips the 15-minute TV fallback when MakeMKV reports an unrecovered read error so a bonus feature does not masquerade as a completed movie rip.
- **BOM-free JSON:** PowerShell 5.1 `Set-Content -Encoding UTF8` writes a BOM that breaks strict JSON readers. Status JSON writers use `UTF8Encoding($false)` and Python readers use `utf-8-sig`.
- **Runtime cross-check:** `dvd-agent.py` warns when the Wikipedia/Wikidata runtime diverges from `disc-info.txt` by more than 8 minutes (catches remakes, sequels, and unrelated collisions).
- **Double audio on kung fu discs:** keep `keep_all_audio: true` for original + dub; set `keep_all_audio: false` on English-native martial arts titles to suppress the genre heuristic.

## Legal note

This repository contains no copyrighted media, posters, or decryption keys. Only rip discs you own and check your local copyright laws regarding circumvention (e.g., DMCA in the US).

## License

Apache License 2.0. See [LICENSE](LICENSE).
