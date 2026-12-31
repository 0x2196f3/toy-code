import argparse
import logging
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from multiprocessing import Pool, cpu_count
from pathlib import Path

HERE = Path(__file__).resolve().parent
CWD = Path.cwd()

SRC_ROOT = Path("./input")
DST_ROOT = Path("./output")
MAGICK = Path("./ImageMagick-full/magick.exe")
MAGICK_FALLBACKS = [
    "./ImageMagick-full/magick",
    "./magick.exe",
    "./magick",
    "magick",
]
OUTPUT_FORMAT = "webp"
INPUT_FORMAT = ["png", "webp"]
QUALITY = "90"
WORKERS = max(1, cpu_count() - 1)
MAX_FILES_PER_JOB = 200
COPY_THREADS = max(4, cpu_count())

EXCLUDE_FILENAMES = {
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
    "ehthumbs.db",
}

EXCLUDE_EXTENSIONS = {
    ".exe",
    ".py",
    ".pyc",
    ".bat",
    ".sh",
    ".txt",
    ".md",
    ".log",
    ".tmp",
}

SUPPORTED_OUT = {"jpg", "webp"}
SUPPORTED_IN = {"png", "webp", "jpg", "jpeg"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler()
    ],
)

summary = {
    "dirs_created": 0,
    "input_found": 0,
    "output_converted": 0,
    "output_skipped_exists": 0,
    "non_input_found": 0,
    "non_input_synced": 0,
    "non_input_skipped": 0,
    "files_ignored_src": 0,
    "files_deleted": 0,
    "dirs_deleted": 0,
    "convert_errors": 0,
    "copy_errors": 0,
    "delete_errors": 0,
}

def build_parser():
    parser = argparse.ArgumentParser(description="Convert images to one lossy output format.")
    parser.add_argument("-i", "--input", default=None, help=f"source directory (default: {SRC_ROOT})")
    parser.add_argument("-o", "--output", default=None, help=f"destination directory (default: {DST_ROOT})")
    parser.add_argument("-m", "--magick", default=None, help="ImageMagick executable (default: auto-detect)")
    parser.add_argument("-f", "--format", "--output-format", dest="output_format", default=None,
                        help=f"output format, jpg or webp (default: {OUTPUT_FORMAT})")
    parser.add_argument("--input-format", nargs="+", default=None,
                        help=f"source extensions to convert (default: {' '.join(INPUT_FORMAT)})")
    parser.add_argument("-q", "--quality", default=None, help=f"output quality (default: {QUALITY})")
    parser.add_argument("-w", "--workers", type=int, default=None,
                        help=f"conversion processes (default: {WORKERS})")
    parser.add_argument("--batch-size", type=int, default=None,
                        help=f"files per mogrify call (default: {MAX_FILES_PER_JOB})")
    parser.add_argument("--copy-threads", type=int, default=None,
                        help=f"copy and delete threads (default: {COPY_THREADS})")
    parser.add_argument("--exclude-filenames", nargs="+", default=None,
                        help=f"filenames to ignore (default: {' '.join(sorted(EXCLUDE_FILENAMES))})")
    parser.add_argument("--exclude-extensions", nargs="+", default=None,
                        help=f"extensions to ignore (default: {' '.join(sorted(EXCLUDE_EXTENSIONS))})")
    return parser

def resolve_path(value, default):
    raw = default if value is None else value
    path = Path(raw)
    if path.is_absolute():
        return path
    return (HERE if value is None else CWD) / path

def resolve_magick(value):
    candidates = [value] if value is not None else [MAGICK] + MAGICK_FALLBACKS
    for item in candidates:
        text = str(item)
        looks_like_path = "/" in text or "\\" in text or Path(text).is_absolute()
        if looks_like_path:
            path = Path(text)
            base = CWD if value is not None else HERE
            target = path if path.is_absolute() else base / path
            if target.is_file() and os.access(target, os.X_OK):
                return str(target)
        else:
            found = shutil.which(text)
            if found:
                return found
    if value is not None:
        raise SystemExit(f"Magick executable not found: {value}")
    raise SystemExit("No ImageMagick magick executable found")

def is_excluded(name, exclude_filenames, exclude_extensions):
    nl = name.lower()
    return nl in exclude_filenames or os.path.splitext(nl)[1] in exclude_extensions

def get_index(root_dir):
    idx, dirs = {}, set()
    if not os.path.exists(root_dir):
        return idx, dirs
    stack = [("", root_dir)]
    while stack:
        rel_dir, current_dir = stack.pop()
        try:
            with os.scandir(current_dir) as it:
                for entry in it:
                    try:
                        rel_path = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
                        if entry.is_dir(follow_symlinks=False):
                            dirs.add(rel_path)
                            stack.append((rel_path, entry.path))
                        else:
                            st = entry.stat(follow_symlinks=False)
                            idx[rel_path] = max(st.st_mtime, st.st_ctime)
                    except OSError:
                        pass
        except OSError:
            pass
    return idx, dirs

def run_mogrify(job):
    magick, out_fmt, quality, src_dir, dst_dir, files = job
    cmd = [magick, "mogrify", "-path", dst_dir, "-format", out_fmt, "-quality", quality]
    cmd.extend([os.path.join(src_dir, f) for f in files])
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return "ok", len(files), src_dir
    except subprocess.CalledProcessError as e:
        return "err", 0, e.stderr.decode(errors="ignore").strip()

def copy_file(task):
    src_root, dst_root, rel = task
    src = os.path.join(src_root, os.path.normpath(rel))
    dst = os.path.join(dst_root, os.path.normpath(rel))
    try:
        shutil.copy2(src, dst)
        return "ok_copy", rel
    except Exception as e:
        return "err_copy", f"Failed to copy {src} to {dst}: {e}"

def delete_file(task):
    dst_root, rel = task
    path = os.path.join(dst_root, os.path.normpath(rel))
    try:
        os.remove(path)
        return "ok_del", path
    except Exception as e:
        return "err_del", f"Delete failed: {path}: {e}"

def main(args):
    src_root = resolve_path(args.input, SRC_ROOT)
    dst_root = resolve_path(args.output, DST_ROOT)
    magick = resolve_magick(args.magick)
    out_fmt = str(args.output_format if args.output_format is not None else OUTPUT_FORMAT).strip().lstrip(".").lower()
    in_formats = args.input_format if args.input_format is not None else INPUT_FORMAT
    in_exts = {"." + str(x).strip().lstrip(".").lower() for x in in_formats}
    quality = str(args.quality if args.quality is not None else QUALITY)
    workers = args.workers if args.workers is not None else WORKERS
    batch_size = args.batch_size if args.batch_size is not None else MAX_FILES_PER_JOB
    copy_threads = args.copy_threads if args.copy_threads is not None else COPY_THREADS
    exclude_filenames = {str(x).lower() for x in
                         (args.exclude_filenames if args.exclude_filenames is not None else EXCLUDE_FILENAMES)}
    exclude_extensions = {"." + str(x).strip().lstrip(".").lower() for x in
                          (args.exclude_extensions if args.exclude_extensions is not None else EXCLUDE_EXTENSIONS)}
    out_ext = "." + out_fmt

    if out_fmt not in SUPPORTED_OUT:
        raise SystemExit(f"Unsupported output format: {out_fmt!r}")
    if not in_exts or any(e.lstrip(".") not in SUPPORTED_IN for e in in_exts):
        raise SystemExit(f"Unsupported input formats: {sorted(in_exts)}")
    if workers < 1 or batch_size < 1 or copy_threads < 1:
        raise SystemExit("workers, batch-size and copy-threads must be positive")

    start = datetime.now()
    logging.info("=== Sync started ===")
    logging.info(
        f"Source: {src_root}  ->  Destination: {dst_root}  "
        f"[output={out_fmt}, input={sorted(e.lstrip('.') for e in in_exts)}, "
        f"quality={quality}, magick={magick}]"
    )

    logging.info("Indexing source tree into memory...")
    src_idx, src_dirs = get_index(src_root)
    logging.info(f"Source entries: {len(src_idx)}")

    logging.info("Indexing destination tree into memory...")
    dst_idx, dst_dirs = get_index(dst_root)
    logging.info(f"Destination entries: {len(dst_idx)}")

    if not os.path.exists(dst_root):
        os.makedirs(dst_root, exist_ok=True)
        summary["dirs_created"] += 1
        logging.info(f"Created directory: {dst_root}")

    for d in src_dirs:
        p = os.path.join(dst_root, os.path.normpath(d))
        if not os.path.exists(p):
            os.makedirs(p, exist_ok=True)
            summary["dirs_created"] += 1
            logging.info(f"Created directory: {p}")

    mogrify_tasks, copy_tasks, delete_targets, mogrify_jobs = {}, [], [], []
    claimed_outputs = {}

    for rel, mtime in src_idx.items():
        name = os.path.basename(rel)
        if is_excluded(name, exclude_filenames, exclude_extensions):
            summary["files_ignored_src"] += 1
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext in in_exts:
            summary["input_found"] += 1
            dst_rel = os.path.splitext(rel)[0] + out_ext
            if dst_rel in claimed_outputs:
                logging.warning(
                    f"Output name collision on {dst_rel}: source {rel} vs source "
                    f"{claimed_outputs[dst_rel]}; last one in scan order wins"
                )
            else:
                claimed_outputs[dst_rel] = rel
            if dst_rel not in dst_idx or dst_idx[dst_rel] < mtime:
                mogrify_tasks.setdefault(os.path.dirname(rel), []).append(name)
            else:
                summary["output_skipped_exists"] += 1
        else:
            summary["non_input_found"] += 1
            if rel not in dst_idx or dst_idx[rel] < mtime:
                copy_tasks.append(rel)
            else:
                summary["non_input_skipped"] += 1

    for rel in dst_idx:
        name = os.path.basename(rel)
        if is_excluded(name, exclude_filenames, exclude_extensions):
            delete_targets.append(rel)
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext == out_ext:
            stem = os.path.splitext(rel)[0]
            if not any(stem + e in src_idx for e in in_exts) and rel not in src_idx:
                delete_targets.append(rel)
        elif rel not in src_idx:
            delete_targets.append(rel)

    for d, files in mogrify_tasks.items():
        src_d = os.path.join(src_root, os.path.normpath(d)) if d else str(src_root)
        dst_d = os.path.join(dst_root, os.path.normpath(d)) if d else str(dst_root)
        for i in range(0, len(files), batch_size):
            mogrify_jobs.append((magick, out_fmt, quality, src_d, dst_d, files[i:i + batch_size]))

    logging.info(f"Tasks gathered: {len(mogrify_jobs)} conversion batches, {len(copy_tasks)} file copies.")

    if mogrify_jobs:
        pool_workers = min(workers, len(mogrify_jobs))
        logging.info(f"Starting conversion pool with {pool_workers} workers for {len(mogrify_jobs)} batches...")
        with Pool(processes=pool_workers) as pool:
            for status, count, msg in pool.imap_unordered(run_mogrify, mogrify_jobs):
                if status == "ok":
                    summary["output_converted"] += count
                    logging.info(f"Converted {count} files in {msg}")
                else:
                    summary["convert_errors"] += 1
                    logging.error(f"Error converting: {msg}")

    if copy_tasks:
        logging.info(f"Syncing {len(copy_tasks)} non-input files with {copy_threads} threads...")
        tasks = [(src_root, dst_root, rel) for rel in copy_tasks]
        with ThreadPoolExecutor(max_workers=copy_threads) as ex:
            for status, msg in ex.map(copy_file, tasks):
                if status == "ok_copy":
                    summary["non_input_synced"] += 1
                    logging.info(f"Synced: {os.path.basename(msg)}")
                else:
                    summary["copy_errors"] += 1
                    logging.error(msg)

    if delete_targets:
        logging.info(f"Deleting {len(delete_targets)} extra files from destination...")
        tasks = [(dst_root, rel) for rel in delete_targets]
        with ThreadPoolExecutor(max_workers=copy_threads) as ex:
            for status, msg in ex.map(delete_file, tasks):
                if status == "ok_del":
                    summary["files_deleted"] += 1
                    logging.info(f"Deleted extra file: {msg}")
                else:
                    summary["delete_errors"] += 1
                    logging.error(msg)

    for d in sorted(list(dst_dirs), key=lambda x: x.count("/"), reverse=True):
        if d not in src_dirs:
            p = os.path.join(dst_root, os.path.normpath(d))
            try:
                if not os.listdir(p):
                    os.rmdir(p)
                    summary["dirs_deleted"] += 1
                    logging.info(f"Deleted empty directory: {p}")
            except Exception as e:
                summary["delete_errors"] += 1
                logging.error(f"Failed to delete directory {p}: {e}")

    end = datetime.now()
    duration = (end - start).total_seconds()
    logging.info("=== Sync finished ===")

    out_label = out_fmt.upper()
    in_label = "/".join(e.lstrip(".").upper() for e in sorted(in_exts))
    summary_lines = [
        f"Start time: {start.isoformat()}",
        f"End time:   {end.isoformat()}",
        f"Duration:   {duration:.2f} seconds",
        "-" * 30,
        f"Directories created: {summary['dirs_created']}",
        "-" * 30,
        f"Source files ignored (Excluded): {summary['files_ignored_src']}",
        "-" * 30,
        f"{in_label} files found in source: {summary['input_found']}",
        f"{out_label}s converted/updated: {summary['output_converted']}",
        f"{out_label}s skipped (up to date): {summary['output_skipped_exists']}",
        "-" * 30,
        f"Non-input files found: {summary['non_input_found']}",
        f"Non-input files synced/updated: {summary['non_input_synced']}",
        f"Non-input files skipped (up to date): {summary['non_input_skipped']}",
        "-" * 30,
        f"Files deleted in dest: {summary['files_deleted']}",
        f"Directories deleted in dest: {summary['dirs_deleted']}",
        "-" * 30,
        f"Conversion errors: {summary['convert_errors']}",
        f"Copy errors: {summary['copy_errors']}",
        f"Deletion errors: {summary['delete_errors']}",
    ]
    logging.info("Summary:\n" + "\n".join(summary_lines))
    print("\n".join(summary_lines))

if __name__ == "__main__":
    main(build_parser().parse_args())
    if len(sys.argv) == 1:
        input("Press Enter to exit...")
