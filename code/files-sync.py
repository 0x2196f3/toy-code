#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

CHUNK_SIZE = 1024 * 1024

def norm(path: str) -> str:
    return os.path.normpath(path)


def is_within(path: str, parent: str) -> bool:
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:
        return False


def hash_file(path: str) -> Tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb", buffering=0) as handle:
        while True:
            block = handle.read(CHUNK_SIZE)
            if not block:
                break
            digest.update(block)
            total += len(block)
    return total, digest.hexdigest()


@dataclass(frozen=True)
class FileEntry:
    root: str
    rel: str
    size: int
    sha: str

    @property
    def path(self) -> str:
        return os.path.join(self.root, self.rel)

    @property
    def key(self) -> Tuple[int, str]:
        return (self.size, self.sha)


def scan_tree(root: str) -> Tuple[List[FileEntry], List[str], Set[str]]:
    files: List[FileEntry] = []
    links: List[str] = []
    dirs: Set[str] = set()

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        if rel_dir != ".":
            dirs.add(rel_dir)

        for name in dirnames:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                links.append(os.path.relpath(full, root))

        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            if os.path.islink(full):
                links.append(rel)
                continue
            if not os.path.isfile(full):
                continue
            size, sha = hash_file(full)
            files.append(FileEntry(root, rel, size, sha))

    return files, links, dirs


@dataclass
class Op:
    kind: str
    src: Optional[FileEntry] = None
    dst: Optional[FileEntry] = None
    target_rel: Optional[str] = None
    cur: Optional[str] = None


def build_plan(src_files: List[FileEntry],
               dst_files: List[FileEntry]) -> List[Op]:
    by_key: Dict[Tuple[int, str], List[FileEntry]] = defaultdict(list)
    for entry in dst_files:
        by_key[entry.key].append(entry)

    used_dst: Set[int] = set()
    handled_src: Set[int] = set()
    ops: List[Op] = []

    for src in src_files:
        for dst in by_key.get(src.key, []):
            if id(dst) not in used_dst and dst.rel == src.rel:
                used_dst.add(id(dst))
                handled_src.add(id(src))
                ops.append(Op("keep", src=src, dst=dst, target_rel=src.rel))
                break

    for src in src_files:
        if id(src) in handled_src:
            continue
        candidates = [d for d in by_key.get(src.key, []) if id(d) not in used_dst]
        if candidates:
            dst = candidates[0]
            used_dst.add(id(dst))
            handled_src.add(id(src))
            ops.append(Op("move", src=src, dst=dst,
                          target_rel=src.rel, cur=dst.path))
        else:
            handled_src.add(id(src))
            ops.append(Op("copy", src=src, target_rel=src.rel))

    for dst in dst_files:
        if id(dst) not in used_dst:
            ops.append(Op("delete", dst=dst))

    return ops

def execute_plan(ops: List[Op],
                 dst_files: List[FileEntry],
                 src_dirs: Set[str],
                 dst_root: str) -> Dict[str, int]:
    stats: Dict[str, int] = defaultdict(int)

    deleted_ids = {id(op.dst) for op in ops if op.kind == "delete"}
    for op in ops:
        if op.kind == "delete":
            try:
                os.unlink(op.dst.path)
                stats["deleted"] += 1
            except FileNotFoundError:
                pass

    for rel in src_dirs:
        path = norm(os.path.join(dst_root, rel))
        if os.path.islink(path) or os.path.isfile(path):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass

    for rel in src_dirs:
        os.makedirs(os.path.join(dst_root, rel), exist_ok=True)
    for op in ops:
        if op.kind in ("keep", "move", "copy"):
            parent = os.path.dirname(os.path.join(dst_root, op.target_rel))
            if parent:
                os.makedirs(parent, exist_ok=True)

    occupied: Set[str] = set()
    for entry in dst_files:
        if id(entry) in deleted_ids:
            continue
        path = norm(entry.path)
        if os.path.exists(path) and not os.path.isdir(path):
            occupied.add(path)

    pending = [op for op in ops if op.kind in ("move", "copy")]

    while pending:
        occupied = {p for p in occupied if os.path.exists(p)}

        progressed = False
        for op in list(pending):
            target = norm(os.path.join(dst_root, op.target_rel))

            if (os.path.isdir(target) and not os.path.islink(target)
                    and target not in {norm(os.path.join(dst_root, r)) for r in src_dirs}
                    and target != norm(dst_root)):
                shutil.rmtree(target)
                occupied = {p for p in occupied
                            if p != target and not p.startswith(target + os.sep)}

            if target in occupied:
                continue

            if op.kind == "move":
                source = norm(op.cur)
                if os.path.exists(source):
                    os.rename(source, target)
                    occupied.discard(source)
                    stats["moved"] += 1
                else:
                    shutil.copyfile(op.src.path, target)
                    stats["copied"] += 1
            else:
                shutil.copyfile(op.src.path, target)
                stats["copied"] += 1

            occupied.add(target)
            pending.remove(op)
            progressed = True

        if pending and not progressed:
            mover = next((o for o in pending if o.kind == "move"), None)
            if mover is None:
                for op in list(pending):
                    target = norm(os.path.join(dst_root, op.target_rel))
                    if os.path.isfile(target):
                        os.unlink(target)
                    shutil.copyfile(op.src.path, target)
                    stats["copied"] += 1
                    pending.remove(op)
                continue

            old = norm(mover.cur)
            tmp = old + ".sync-swap-" + uuid.uuid4().hex[:8]
            os.rename(old, tmp)
            occupied.discard(old)
            occupied.add(tmp)
            mover.cur = tmp

    keep_dirs = {norm(os.path.join(dst_root, r)) for r in src_dirs}
    for dirpath, _dirnames, _filenames in os.walk(dst_root, topdown=False):
        current = norm(dirpath)
        if current == norm(dst_root) or current in keep_dirs:
            continue
        try:
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
        except OSError:
            pass

    stats["kept"] = sum(1 for op in ops if op.kind == "keep")
    return stats


def write_cache(src_root: str, dst_root: str,
                src_files: List[FileEntry],
                dst_files: List[FileEntry]) -> str:
    cache_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "cache.json")
    payload = {
        "version": 1,
        "src_root": src_root,
        "dst_root": dst_root,
        "src": {f.rel: {"size": f.size, "sha256": f.sha} for f in src_files},
        "dst": {f.rel: {"size": f.size, "sha256": f.sha} for f in dst_files},
    }
    with open(cache_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return cache_path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Synchronize directories by size + SHA-256: prefer moving within dst, then copy, and delete extra files.",
        formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("-i", "--src", required=True, help="Source directory")
    parser.add_argument("-o", "--dst", required=True, help="Destination directory")
    parser.add_argument("--cache", nargs="?", const="true", default="false",
                        help="When true, write the scanned size/SHA-256 data to cache.json in the same directory as the script (default: false)")
    args = parser.parse_args(argv)

    use_cache = str(args.cache).strip().lower() in ("1", "true", "yes", "on")
    src_root = os.path.abspath(args.src)
    dst_root = os.path.abspath(args.dst)

    if not os.path.isdir(src_root):
        raise ValueError(f"Source directory does not exist or is not a directory: {src_root}")
    if os.path.exists(dst_root) and not os.path.isdir(dst_root):
        raise ValueError(f"Destination path exists but is not a directory: {dst_root}")
    if is_within(dst_root, src_root) or is_within(src_root, dst_root):
        raise ValueError("src and dst cannot be nested within each other (to avoid scanning themselves)")

    os.makedirs(dst_root, exist_ok=True)

    src_files, src_links, src_dirs = scan_tree(src_root)
    dst_files, dst_links, _dst_dirs = scan_tree(dst_root)

    ops = build_plan(src_files, dst_files)
    stats = execute_plan(ops, dst_files, src_dirs, dst_root)

    cache_path = None
    if use_cache:
        cache_path = write_cache(src_root, dst_root, src_files, dst_files)

    print("Synchronization complete: "
          f"kept {stats['kept']}, moved {stats['moved']}, "
          f"copied {stats['copied']}, deleted {stats['deleted']}, "
          f"links skipped {len(src_links) + len(dst_links)}")
    if cache_path:
        print(f"Cache: {cache_path}")
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        if os.environ.get("SYNC_DEBUG"):
            raise
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)
