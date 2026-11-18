#!/usr/bin/env python3

import json
import shlex
import sys
from pathlib import Path

ROOT = Path(".").resolve()
DEST_PREFIX = "/models"
OUTPUT = ROOT / "template.yaml"
EXTRA_ARGS = "-lm dio -c 16384"


def find_gguf_files(root):
    return sorted(
        (
            p for p in root.rglob("*")
            if p.is_file()
            and p.suffix.lower() == ".gguf"
            and "mmproj" not in p.name.lower()
        ),
        key=lambda p: (p.as_posix().lower(), p.as_posix()),
    )


def unique_model_name(base_name, models, path):
    if base_name not in models:
        return base_name

    suffix = 2
    while f"{base_name}-{suffix}" in models:
        suffix += 1

    name = f"{base_name}-{suffix}"
    print(
        f"Warning: duplicate model name {base_name!r} for {path}; "
        f"using {name!r}",
        file=sys.stderr,
    )
    return name


def build_models_dict(gguf_paths, root):
    models = {}

    for path in gguf_paths:
        name = unique_model_name(path.stem, models, path)
        relative_path = path.relative_to(root)
        model_path = f"{DEST_PREFIX}/{relative_path.as_posix()}"

        cmd = (
            f"/app/llama-server --port ${{PORT}} "
            f"-m {shlex.quote(model_path)} {EXTRA_ARGS}"
        )
        models[name] = {"cmd": cmd}

    return models


def yaml_string(value):
    return json.dumps(value, ensure_ascii=False)


def models_to_yaml(models):
    if not models:
        return "models: {}\n"

    lines = ["models:"]
    for name in sorted(models):
        lines.append(f"  {yaml_string(name)}:")
        lines.append(f"    cmd: {yaml_string(models[name]['cmd'])}")

    return "\n".join(lines) + "\n"


def main():
    gguf_files = find_gguf_files(ROOT)
    models = build_models_dict(gguf_files, ROOT)

    OUTPUT.write_text(models_to_yaml(models), encoding="utf-8")
    print(f"Found {len(gguf_files)} model file(s). Saved YAML to {OUTPUT}")


if __name__ == "__main__":
    main()
