#!/usr/bin/env python3

import json
import urllib.request
from pathlib import Path

API_URL = "http://192.168.2.212:8080/v1/chat/completions"
MODEL = "local-model"
TRANSLATE_PROMPT = "Translate the following text into Chinese (Simplified). Note that you should only output the translated result without any additional explanation"
SOURCE_DIR = Path("./article")
OUTPUT_DIR = Path("./article/translated")


def translate(text: str) -> str:
    payload = {
        "model": MODEL,
        "messages": [
            # {"role": "system", "content": TRANSLATE_PROMPT},
            {"role": "user", "content": TRANSLATE_PROMPT + "\n" + text},
        ],
        "temperature": 0,
        "stream": False,
    }

    request = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(request) as response:
        result = json.loads(response.read().decode("utf-8"))

    return result["choices"][0]["message"]["content"]


def main() -> None:
    if not SOURCE_DIR.is_dir():
        raise SystemExit(f"Source directory not found: {SOURCE_DIR}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    for source_path in sorted(SOURCE_DIR.glob("*.txt")):
        print(f"Translating {source_path.name}...")
        article = source_path.read_text(encoding="utf-8")
        translated = translate(article)
        output_path = OUTPUT_DIR / source_path.name
        output_path.write_text(translated, encoding="utf-8")
        print(f"Saved {output_path}")


if __name__ == "__main__":
    main()
