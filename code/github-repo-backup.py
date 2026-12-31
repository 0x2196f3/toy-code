#!/usr/bin/env python3

import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

USERNAME = "0x2196f3"


def run(command):
    return subprocess.run(
        command,
        text=True,
        capture_output=True,
        check=False,
    )


def get_public_repos(username):
    repos = []
    page = 1

    while True:
        url = (
            f"https://api.github.com/users/{quote(username, safe='')}/repos"
            f"?type=public&per_page=100&page={page}"
        )
        result = run([
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--header",
            "Accept: application/vnd.github+json",
            url,
        ])

        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "GitHub API request failed")

        try:
            page_repos = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"GitHub returned invalid JSON: {exc}") from exc

        if not isinstance(page_repos, list):
            raise RuntimeError(f"Unexpected GitHub API response: {page_repos}")

        repos.extend(page_repos)
        if len(page_repos) < 100:
            break
        page += 1

    return repos


def main():
    try:
        repos = get_public_repos(USERNAME)
    except RuntimeError as exc:
        print(f"Could not list repositories: {exc}", file=sys.stderr)
        return 1

    for repo in repos:
        name = repo.get("name")
        clone_url = repo.get("clone_url")

        if not name or name in {".", ".."} or "/" in name or not clone_url:
            print(f"Skipping invalid repository entry: {repo!r}", file=sys.stderr)
            continue

        destination = Path.cwd() / name

        if destination.exists():
            check = run([
                "git", "-C", str(destination),
                "rev-parse", "--is-inside-work-tree",
            ])

            if check.returncode == 0 and check.stdout.strip() == "true":
                print(f"Updating {name}...")
                update = run([
                    "git", "-C", str(destination),
                    "pull", "--ff-only",
                ])
                if update.stdout:
                    print(update.stdout, end="")
                if update.stderr:
                    print(update.stderr, end="", file=sys.stderr)
                if update.returncode != 0:
                    print(f"Failed to update {name}.", file=sys.stderr)
            else:
                print(
                    f"Skipping {name}: the destination exists but is not a Git repo.",
                    file=sys.stderr,
                )
            continue

        print(f"Cloning {name}...")
        clone = run(["git", "clone", clone_url, str(destination)])
        if clone.stdout:
            print(clone.stdout, end="")
        if clone.stderr:
            print(clone.stderr, end="", file=sys.stderr)
        if clone.returncode != 0:
            print(f"Failed to clone {name}.", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
