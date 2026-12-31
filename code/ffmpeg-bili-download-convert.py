#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import base64
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "converted"

MAX_FOLDER_BYTES = 80
MAX_NAME_BYTES = 150


def find_ffmpeg():
    names = ["ffmpeg.exe", "ffmpeg"] if os.name == "nt" else ["ffmpeg"]
    for name in names:
        p = BASE_DIR / name
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
    for name in names:
        p = shutil.which(name)
        if p:
            return p
    return None


def sanitize(name, max_bytes, fallback="untitled"):
    if not isinstance(name, str):
        name = "" if name is None else str(name)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip()
    name = name.rstrip(" .")
    if not name:
        name = fallback
    while len(name.encode("utf-8")) > max_bytes and len(name) > 1:
        name = name[:-1]
    return name.rstrip(" .") or fallback


def find_media_dir(video_dir, entry):
    if (video_dir / "video.m4s").is_file():
        return video_dir
    cands = [p for p in sorted(video_dir.iterdir())
             if p.is_dir() and (p / "video.m4s").is_file()]
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    quality = str(entry.get("video_quality", ""))
    for c in cands:
        if c.name == quality:
            return c
    return cands[0]


def unique_path(path):
    if not path.exists():
        return path
    i = 2
    while True:
        cand = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not cand.exists():
            return cand
        i += 1


def run_ffmpeg(cmd):
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def tail_text(data, limit=300):
    text = data.decode("utf-8", "replace").strip()
    return text[-limit:] if text else "(no output)"


def format_date(entry):
    ts = entry.get("time_create_stamp")
    if not isinstance(ts, (int, float)) or ts <= 0:
        return None
    try:
        return datetime.datetime.fromtimestamp(
            ts / 1000.0, datetime.timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def scan_videos():
    videos, errors, warnings = [], [], []
    try:
        top_dirs = sorted(BASE_DIR.iterdir())
    except OSError as exc:
        return videos, [(str(BASE_DIR), f"cannot read directory: {exc}")], warnings

    for playlist_dir in top_dirs:
        if not playlist_dir.is_dir() or playlist_dir.name.startswith("."):
            continue
        if playlist_dir.name == OUTPUT_DIR.name:
            continue
        try:
            c_dirs = sorted(
                c for c in playlist_dir.iterdir()
                if c.is_dir() and c.name.startswith("c_")
                and (c / "entry.json").is_file()
            )
        except OSError as exc:
            errors.append((str(playlist_dir), f"cannot read directory: {exc}"))
            continue
        if not c_dirs:
            continue

        for c_dir in c_dirs:
            entry_path = c_dir / "entry.json"
            try:
                raw_bytes = entry_path.read_bytes()
                entry = json.loads(raw_bytes.decode("utf-8-sig"))
            except Exception as exc:
                errors.append((str(entry_path),
                               f"cannot parse entry.json: {exc}"))
                continue
            if not isinstance(entry, dict):
                errors.append((str(entry_path),
                               "entry.json is not a JSON object"))
                continue

            media_dir = find_media_dir(c_dir, entry)
            if media_dir is None:
                errors.append((str(c_dir),
                               "no subdirectory containing video.m4s"))
                continue

            page = entry.get("page_data") or {}
            raw_title = entry.get("title") or playlist_dir.name
            raw_part = page.get("part") or c_dir.name
            playlist = sanitize(raw_title, MAX_FOLDER_BYTES,
                                fallback=playlist_dir.name)
            name = sanitize(raw_part, MAX_NAME_BYTES, fallback=c_dir.name)

            audio = media_dir / "audio.m4s"
            if not audio.is_file():
                warnings.append((str(c_dir),
                                 "audio.m4s not found, converting video-only"))

            cover = c_dir / "cover.jpg"
            videos.append({
                "src": c_dir,
                "video": media_dir / "video.m4s",
                "audio": audio if audio.is_file() else None,
                "cover": cover if cover.is_file() else None,
                "playlist": playlist,
                "name": name,
                "raw_title": raw_title,
                "raw_part": raw_part,
                "entry": entry,
                "entry_b64": base64.b64encode(raw_bytes).decode("ascii").rstrip("="),
            })
    return videos, errors, warnings


def build_command(ffmpeg, item, out_path, include_entry=True):
    cmd = [ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(item["video"])]
    audio_idx = None
    cover_idx = None
    if item["audio"] is not None:
        audio_idx = 1
        cmd += ["-i", str(item["audio"])]
    if item["cover"] is not None:
        cover_idx = (audio_idx + 1) if audio_idx is not None else 1
        cmd += ["-i", str(item["cover"])]

    cmd += ["-map", "0:v:0"]
    if audio_idx is not None:
        cmd += ["-map", f"{audio_idx}:a:0"]
    if cover_idx is not None:
        cmd += ["-map", f"{cover_idx}:v:0"]

    if cover_idx is not None:
        cmd += ["-c:v:0", "copy",
                "-c:v:1", "mjpeg", "-disposition:v:1", "attached_pic"]
    else:
        cmd += ["-c:v", "copy"]
    if audio_idx is not None:
        cmd += ["-c:a", "copy"]

    cmd += ["-map_metadata", "-1"]
    entry = item["entry"]
    cmd += ["-metadata", f"title={item['raw_part']}"]
    owner = entry.get("owner_name")
    if owner:
        cmd += ["-metadata", f"artist={owner}"]
    date = format_date(entry)
    if date:
        cmd += ["-metadata", f"date={date}"]
    if include_entry and item["entry_b64"]:
        cmd += ["-metadata", f"comment={item['entry_b64']}"]

    cmd.append(str(out_path))
    return cmd


def convert_one(ffmpeg, item, group_size):
    if group_size == 1:
        if item["raw_part"] == item["raw_title"]:
            out_path = OUTPUT_DIR / f"{item['playlist']}.mp4"
        else:
            out_path = OUTPUT_DIR / f"{item['playlist']}_{item['name']}.mp4"
    else:
        out_path = OUTPUT_DIR / item["playlist"] / f"{item['name']}.mp4"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path = unique_path(out_path)

    notes = []
    cmd = build_command(ffmpeg, item, out_path,
                        include_entry=item["entry_b64"] is not None)
    proc = run_ffmpeg(cmd)
    if proc.returncode != 0 and item["entry_b64"]:
        notes.append("could not embed entry.json as base64; "
                     "converted without it")
        proc = run_ffmpeg(build_command(ffmpeg, item, out_path,
                                        include_entry=False))
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + tail_text(proc.stderr))
    return out_path, notes


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except Exception:
        pass

    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        print("[ERROR] ffmpeg not found: put ffmpeg(.exe) next to this "
              "script, or install it somewhere in PATH.")
        sys.exit(2)
    print("Using ffmpeg: %s" % ffmpeg)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    videos, errors, warnings = scan_videos()
    group_sizes = Counter(v["playlist"] for v in videos)
    print("Scan done: %d video(s) in %d playlist(s)"
          % (len(videos), len(group_sizes)))
    for src, msg in warnings:
        print("[WARN] %s: %s" % (src, msg))
    if not videos and not errors:
        print("Nothing to convert: no <playlist>/<c_id>/<quality>/video.m4s "
              "structure found under %s" % BASE_DIR)

    ok = 0
    for item in videos:
        try:
            out, notes = convert_one(ffmpeg, item,
                                     group_sizes[item["playlist"]])
        except Exception as exc:
            errors.append((str(item["src"]), str(exc)))
            print("[FAIL] %s -> %s" % (item["src"], exc))
            continue
        ok += 1
        for msg in notes:
            warnings.append((str(item["src"]), msg))
            print("[WARN] %s: %s" % (item["src"], msg))
        print("[OK]   %s" % out.relative_to(OUTPUT_DIR))

    print()
    print("Converted: %d / %d" % (ok, len(videos)))
    print("Warnings: %d" % len(warnings))
    if errors:
        print("Errors (%d):" % len(errors))
        for src, msg in errors:
            print("  [ERR]  %s: %s" % (src, msg))
        sys.exit(1)
    print("Done without errors.")


if __name__ == "__main__":
    main()