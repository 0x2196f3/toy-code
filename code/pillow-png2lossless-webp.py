from __future__ import annotations

import argparse
import html
import multiprocessing as mp
import os
import re
import shutil
import struct
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

try:
    from PIL import Image
except ImportError:
    sys.exit("Pillow is required: pip install pillow")

WEBP_KW: dict[str, Any] = dict(
    format="WEBP",
    lossless=True,
    quality=100,
    method=6,
    exact=True,
)
XMP_PREFIX = "pngmeta"
XMP_NS = "https://example.com/png2webp/metadata/1.0/"
BINARY_INFO_KEYS = frozenset({"icc_profile", "exif", "xmp"})
XMP_INFO_KEYS = frozenset({"xmp", "XML:com.adobe.xmp", "Raw profile type xmp"})

DEFAULT_INPUT = "./png"
DEFAULT_OUTPUT = "./webp"
DEFAULT_QUIET = False
try:
    _CPU_COUNT = len(os.sched_getaffinity(0))
except AttributeError:
    _CPU_COUNT = os.cpu_count() or 1
DEFAULT_WORKERS = max(1, _CPU_COUNT - 1)


def human(n: float | int) -> str:
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024.0:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024.0
    return f"{n:.2f} PiB"


def decode_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.decode("latin-1")
    return None


def stringify(value: Any) -> str | None:
    text = decode_text(value)
    if text is not None:
        return text
    if isinstance(value, (bool, int, float, tuple, list, dict)) or value is None:
        return repr(value)
    return None


def looks_like_xmp(value: str) -> bool:
    return "<?xpacket" in value or "<x:xmpmeta" in value or "<rdf:RDF" in value


def png_icc(im: Image.Image) -> bytes | None:
    icc = im.info.get("icc_profile")
    if isinstance(icc, (bytes, bytearray)) and icc:
        return bytes(icc)
    return None


def png_exif(im: Image.Image) -> bytes | None:
    exif = im.info.get("exif")
    if isinstance(exif, (bytes, bytearray)) and exif:
        return bytes(exif)
    return None


def decode_raw_xmp(value: str) -> str:
    lines = value.splitlines()
    if len(lines) >= 3 and lines[0].strip() == "xmp":
        try:
            raw = bytes.fromhex("".join(lines[2:]))
            return raw.decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return value
    return value


def png_meta(im: Image.Image) -> dict[str, str]:
    meta: dict[str, str] = {}
    for key, value in im.info.items():
        if key in BINARY_INFO_KEYS or key in XMP_INFO_KEYS:
            continue
        text = stringify(value)
        if text is None or looks_like_xmp(text):
            continue
        meta[key] = text
    return meta


def png_xmp(im: Image.Image) -> str | None:
    for key in ("xmp", "XML:com.adobe.xmp"):
        value = decode_text(im.info.get(key))
        if value and looks_like_xmp(value):
            return value
    value = decode_text(im.info.get("Raw profile type xmp"))
    if value:
        value = decode_raw_xmp(value)
        if looks_like_xmp(value):
            return value
    for key, raw in im.info.items():
        if key in BINARY_INFO_KEYS or key in XMP_INFO_KEYS:
            continue
        value = decode_text(raw)
        if value and looks_like_xmp(value):
            return value
    return None


def build_xmp(meta: dict[str, str]) -> str:
    props = []
    for key, value in meta.items():
        tag = re.sub(r"[^A-Za-z0-9_]", "_", key)
        if not tag or tag[0].isdigit():
            tag = "k_" + tag
        props.append(
            f"   <{XMP_PREFIX}:{tag}>{html.escape(value, quote=True)}</{XMP_PREFIX}:{tag}>"
        )
    return (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="png2webp">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        f'  <rdf:Description rdf:about="" xmlns:{XMP_PREFIX}="{XMP_NS}">\n'
        + "\n".join(props)
        + "\n"
        "  </rdf:Description>\n"
        " </rdf:RDF>\n"
        "</x:xmpmeta>\n"
        '<?xpacket end="w"?>'
    )


def append_text_chunk(path: Path, meta: dict[str, str]) -> None:
    payload = b"".join(
        key.encode("utf-8") + b"\x00" + value.encode("utf-8") + b"\x00"
        for key, value in meta.items()
    )
    chunk = b"tEXt" + struct.pack("<I", len(payload)) + payload
    if len(payload) & 1:
        chunk += b"\x00"
    with open(path, "r+b") as f:
        f.seek(4)
        riff_size = struct.unpack("<I", f.read(4))[0]
        f.seek(0, os.SEEK_END)
        if riff_size != f.tell() - 8:
            raise ValueError(f"Invalid RIFF size field: {path}")
        f.write(chunk)
        f.seek(4)
        f.write(struct.pack("<I", riff_size + len(chunk)))


def webp_version() -> str:
    try:
        import PIL.features

        return PIL.features.version("webp") or "?"
    except Exception:
        return "?"


def convert_one(task: tuple[str, str]) -> dict[str, Any]:
    png_path, webp_path = Path(task[0]), Path(task[1])
    rec: dict[str, Any] = {
        "name": png_path.name,
        "png": str(png_path),
        "webp": str(webp_path),
        "error": None,
    }
    try:
        if webp_path.exists():
            rec["skipped"] = True
            return rec
        with Image.open(png_path) as im:
            im.load()
            meta = png_meta(im)
            xmp = png_xmp(im) or build_xmp(meta)
            icc = png_icc(im)
            exif = png_exif(im)
            save_kw: dict[str, Any] = dict(WEBP_KW, xmp=xmp)
            if icc is not None:
                save_kw["icc_profile"] = icc
            if exif is not None:
                save_kw["exif"] = exif
            im.save(webp_path, **save_kw)
        append_text_chunk(webp_path, meta)
        rec["png_bytes"] = png_path.stat().st_size
        rec["webp_bytes"] = webp_path.stat().st_size
    except Exception as exc:
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Recursively convert PNG files to lossless WebP with metadata preserved"
    )
    p.add_argument(
        "-i", "--input", default=DEFAULT_INPUT, help="Input directory (default: %(default)s)"
    )
    p.add_argument(
        "-o", "--output", default=DEFAULT_OUTPUT, help="Output directory (default: %(default)s)"
    )
    p.add_argument(
        "-w",
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help="Worker processes (default: %(default)s)",
    )
    p.add_argument(
        "--quiet",
        action="store_true",
        default=DEFAULT_QUIET,
        help="Do not print per-file progress",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    in_dir = Path(args.input)
    if not in_dir.is_dir():
        sys.exit(f"Input directory does not exist: {in_dir}")
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.workers <= 0:
        args.workers = DEFAULT_WORKERS

    out_resolved = out_dir.resolve()
    pngs: list[Path] = []
    others: list[Path] = []
    for p in in_dir.rglob("*"):
        if not p.is_file():
            continue
        try:
            p.resolve().relative_to(out_resolved)
        except ValueError:
            pass
        else:
            continue
        if p.suffix.lower() == ".png":
            pngs.append(p)
        else:
            others.append(p)

    for p in others:
        dst = out_dir / p.relative_to(in_dir)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
    if others:
        print(f"Copied {len(others)} non-PNG file(s) as-is")

    pngs.sort(key=lambda p: p.stat().st_size, reverse=True)
    tasks: list[tuple[str, str]] = []
    skipped = 0
    for p in pngs:
        dst = (out_dir / p.relative_to(in_dir)).with_suffix(".webp")
        if dst.exists():
            print(f"WARN: destination already exists, skipping: {dst}", file=sys.stderr)
            skipped += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tasks.append((str(p), str(dst)))

    if not tasks:
        print(f"No PNG files to convert: {in_dir}")
        return 0

    print(
        f"Input: {len(tasks)} PNG file(s) | Output: {out_dir} | Workers: {args.workers} | "
        f"libwebp {webp_version()} | lossless method=6 quality=100"
    )

    t0 = time.perf_counter()
    recs: list[dict[str, Any]] = []
    ctx = mp.get_context("spawn")
    with ProcessPoolExecutor(max_workers=args.workers, mp_context=ctx) as pool:
        futs = {pool.submit(convert_one, t): t for t in tasks}
        done = 0
        for fut in as_completed(futs):
            rec = fut.result()
            recs.append(rec)
            done += 1
            if rec.get("skipped"):
                print(f"WARN: destination already exists, skipping: {rec['webp']}", file=sys.stderr)
                continue
            if not args.quiet:
                flag = "OK" if rec["error"] is None else "FAIL"
                print(
                    f"[{done:3d}/{len(futs)}] {flag:4s} {rec['name']:32s} "
                    f"{human(rec.get('png_bytes', 0))} -> {human(rec.get('webp_bytes', 0))}"
                )
            if rec["error"]:
                print(f"  !! {rec['error']}", file=sys.stderr)

    total_png = sum(r.get("png_bytes", 0) for r in recs)
    total_webp = sum(r.get("webp_bytes", 0) for r in recs)
    failed = [r["name"] for r in recs if r["error"]]
    print(f"\n=== Done: {len(recs)} file(s) | {time.perf_counter() - t0:.2f}s ===")
    if skipped:
        print(f"=== Skipped {skipped} file(s) with an existing destination ===")
    if total_png and total_webp:
        print(
            f"=== Size: {human(total_png)} -> {human(total_webp)} "
            f"({100 * (1 - total_webp / total_png):.2f}% saved, "
            f"{total_png / total_webp:.3f}x ratio) ==="
        )
    if failed:
        print(f"=== Failed {len(failed)}: {', '.join(failed[:10])} ===", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
