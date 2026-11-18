from pathlib import Path
import json
import re

root = Path(".")
MAX_FILE_BYTES = 1024 * 1024

files = []
skipped = []

for path in sorted(
    (p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".md", ".txt"}),
    key=lambda p: p.as_posix().lower(),
):
    relative_path = path.relative_to(root).as_posix()
    stat = path.stat()

    if stat.st_size > MAX_FILE_BYTES:
        skipped.append(relative_path)
        continue

    text = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()
    title = lines[0] if lines else ""

    files.append({
        "path": relative_path,
        "title": title,
        "text": text,
        "isMarkdown": path.suffix.lower() == ".md",
        "modified": int(stat.st_mtime),
        "lineCount": len(lines),
        "sizeBytes": stat.st_size,
    })

data_json = json.dumps(files, ensure_ascii=False).replace("<", "\\u003c")

page = r"""<!doctype html>
<html lang="en">

<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Documents</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f6f7f9;
      --surface: #fff;
      --surface-hover: #f1f4f8;
      --fg: #20242a;
      --muted: #68717d;
      --border: #d9dee6;
      --accent: #276ef1;
      --accent-soft: #eaf1ff;
      --input-bg: #fff;
      --shadow: 0 1px 3px rgb(20 30 50 / 7%);
    }

    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #111318;
        --surface: #191c23;
        --surface-hover: #20242d;
        --fg: #e9edf3;
        --muted: #9ba4b1;
        --border: #303642;
        --accent: #83aaff;
        --accent-soft: #202c43;
        --input-bg: #191c23;
        --shadow: 0 1px 4px rgb(0 0 0 / 22%);
      }
    }

    html {
      container-type: scroll-state;
      container-name: page;
    }

    * {
      box-sizing: border-box;
    }

    body {
      max-width: 820px;
      margin: 0 auto;
      padding: 2rem 1rem 3rem;
      background: var(--bg);
      color: var(--fg);
      font: 16px/1.5 system-ui, sans-serif;
    }

    #search-wrap {
      position: relative;
      margin-bottom: 1rem;
    }

    #search {
      width: 100%;
      height: 46px;
      padding: 0.65rem 0.9rem;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: var(--input-bg);
      color: var(--fg);
      font: inherit;
      box-shadow: var(--shadow);
    }

    #search:focus,
    #sort-controls select:focus {
      border-color: var(--accent);
      outline: 2px solid color-mix(in srgb, var(--accent) 25%, transparent);
    }

    #sort-controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.5rem;
      margin-bottom: 1.25rem;
      color: var(--muted);
      font-size: 0.9rem;
    }

    #sort-controls select {
      padding: 0.4rem 0.55rem;
      border: 1px solid var(--border);
      border-radius: 7px;
      background: var(--input-bg);
      color: var(--fg);
      font: inherit;
    }

    #file-list {
      display: grid;
      gap: 0.7rem;
      margin: 0;
      padding: 0;
      list-style: none;
    }

    #file-list li {
      position: relative;
      padding: 0.95rem 3.5rem 0.9rem 1rem;
      border: 1px solid var(--border);
      border-radius: 11px;
      background: var(--surface);
      box-shadow: var(--shadow);
      overflow-wrap: anywhere;
      transition: background 120ms ease, border-color 120ms ease,
        transform 120ms ease;
    }

    #file-list li:hover {
      background: var(--surface-hover);
      transform: translateY(-1px);
    }

    #file-list li.selected {
      border-color: var(--accent);
    }

    .file-open {
      display: block;
      width: 100%;
      padding: 0;
      border: 0;
      background: transparent;
      color: inherit;
      font: inherit;
      text-align: left;
      cursor: pointer;
    }

    .file-open:focus-visible {
      border-radius: 4px;
      outline: 3px solid color-mix(in srgb, var(--accent) 28%, transparent);
      outline-offset: 4px;
    }

    .item-title {
      margin-bottom: 0.12rem;
      font-size: 1.04rem;
      font-weight: 650;
      line-height: 1.35;
    }

    .item-path {
      color: var(--muted);
      font-size: 0.9rem;
    }

    .item-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 0.2rem 0.85rem;
      margin-top: 0.55rem;
      color: var(--muted);
      font-size: 0.8rem;
    }

    #empty-message {
      padding: 1.25rem 0.25rem;
      color: var(--muted);
    }

    .back {
      padding: 0.45rem 0.75rem;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--surface);
      color: var(--fg);
      font: inherit;
      cursor: pointer;
    }

    #viewer > .back:first-child {
      margin-bottom: 1.1rem;
    }

    #viewer > .back:last-child {
      margin-top: 1.5rem;
    }

    .back:hover {
      background: var(--surface-hover);
    }

    .back:focus-visible,
    .scroll-button:focus-visible {
      outline: 3px solid color-mix(in srgb, var(--accent) 28%, transparent);
      outline-offset: 2px;
    }

    #viewer h1 {
      margin: 0.1rem 0 0.15rem;
      font-size: 1.55rem;
      line-height: 1.3;
      overflow-wrap: anywhere;
    }

    #file-path {
      color: var(--muted);
      font-size: 0.9rem;
      overflow-wrap: anywhere;
    }

    #file-meta {
      margin: 0.5rem 0 1.5rem;
      color: var(--muted);
      font-size: 0.85rem;
    }

    #file-content {
      padding: 1rem;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: var(--surface);
      box-shadow: var(--shadow);
      overflow-wrap: anywhere;
    }

    #file-content.plain {
      white-space: pre-wrap;
    }

    #file-content > :last-child {
      margin-bottom: 0;
    }

    #file-content pre {
      overflow-x: auto;
      padding: 1rem;
      border-radius: 8px;
      background: var(--bg);
    }

    #file-content code {
      font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    }

    #file-content a {
      color: var(--accent);
    }

    #file-content img {
      max-width: 100%;
      height: auto;
    }

    #scroll-controls {
      position: fixed;
      right: 1rem;
      bottom: 1rem;
      z-index: 10;
      display: grid;
      gap: 0.55rem;
    }

    .scroll-button {
      visibility: hidden;
      display: grid;
      width: 46px;
      height: 46px;
      padding: 9px;
      place-items: center;
      border: 1px solid var(--border);
      border-radius: 50%;
      background: var(--surface);
      color: var(--fg);
      box-shadow: var(--shadow);
      cursor: pointer;
    }

    .scroll-button:hover {
      background: var(--surface-hover);
      color: var(--accent);
    }

    .scroll-button svg {
      width: 25px;
      height: 25px;
      fill: none;
      stroke: currentColor;
      stroke-linecap: round;
      stroke-linejoin: round;
      stroke-width: 1.8;
    }

    [hidden] {
      display: none !important;
    }

    @media (max-width: 520px) {
      body {
        padding-top: 1rem;
      }

      #file-list li {
        padding: 0.85rem 1rem 0.85rem 0.85rem;
      }

      .item-meta {
        gap: 0.15rem 0.65rem;
      }

      #scroll-controls {
        right: 0.5rem;
        bottom: 0.5rem;
      }
    }

    @container page scroll-state(scrollable: block) {
      .scroll-button {
        visibility: visible;
      }
    }
  </style>
</head>

<body>
  <main id="app">
    <section id="list-view" aria-label="Files">
      <div id="search-wrap">
        <label for="search" hidden>Search files</label>
        <input id="search" type="search" placeholder="Search files…" autocomplete="off">
      </div>

      <div id="sort-controls">
        <label for="sort-by">Sort by</label>
        <select id="sort-by">
          <option value="default">Default order</option>
          <option value="name">Name (A–Z)</option>
          <option value="size">Size</option>
          <option value="modified">Modified time</option>
        </select>

        <label for="sort-direction">Direction</label>
        <select id="sort-direction">
          <option value="asc">Ascending</option>
          <option value="desc">Descending</option>
        </select>
      </div>

      <ul id="file-list"></ul>
      <div id="empty-message" hidden></div>
    </section>

    <section id="viewer" hidden>
      <button class="back" type="button">← Back to files</button>
      <h1 id="file-title"></h1>
      <div id="file-path"></div>
      <div id="file-meta" class="item-meta"></div>
      <div id="file-content"></div>
      <button class="back" type="button">← Back to files</button>
    </section>
  </main>

  <div id="scroll-controls" aria-label="Page navigation">
    <button id="scroll-top" class="scroll-button" type="button" aria-label="Go to top" title="Go to top">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M6 10l6-6 6 6M12 4v16"></path>
      </svg>
    </button>

    <button id="scroll-bottom" class="scroll-button" type="button" aria-label="Go to bottom" title="Go to bottom">
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M6 14l6 6 6-6M12 20V4"></path>
      </svg>
    </button>
  </div>

  <script id="file-data" type="application/json">$DATA_JSON</script>

  <script defer src="https://cdn.jsdelivr.net/npm/marked/lib/marked.umd.js"></script>
  <script defer src="https://cdn.jsdelivr.net/npm/dompurify/dist/purify.min.js"></script>

  <script>
    window.addEventListener("DOMContentLoaded", () => {
      const files = JSON.parse(
        document.getElementById("file-data").textContent
      );

      const listView = document.getElementById("list-view");
      const list = document.getElementById("file-list");
      const viewer = document.getElementById("viewer");
      const search = document.getElementById("search");
      const sortBy = document.getElementById("sort-by");
      const sortDirection = document.getElementById("sort-direction");
      const emptyMessage = document.getElementById("empty-message");
      const fileTitle = document.getElementById("file-title");
      const filePath = document.getElementById("file-path");
      const fileMeta = document.getElementById("file-meta");
      const fileContent = document.getElementById("file-content");

      const readerScrollByPath = new Map();
      const rows = [];

      let currentIndex = -1;
      let listScrollY = 0;

      function debounce(fn, wait) {
        let timer;
        return (...args) => {
          clearTimeout(timer);
          timer = setTimeout(() => fn(...args), wait);
        };
      }

      function formatSize(bytes) {
        const size = Number(bytes) || 0;

        if (size < 1024) return `${size} B`;
        if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
        if (size < 1024 * 1024 * 1024) {
          return `${(size / (1024 * 1024)).toFixed(1)} MB`;
        }
        return `${(size / (1024 * 1024 * 1024)).toFixed(1)} GB`;
      }

      function modifiedToMs(value) {
        const seconds = Number(value);
        return Number.isFinite(seconds) ? seconds * 1000 : NaN;
      }

      function formatModified(value) {
        const date = new Date(modifiedToMs(value));
        return Number.isNaN(date.getTime())
          ? String(value ?? "Unknown")
          : date.toLocaleString();
      }

      function buildMetaSpans(file) {
        const values = [
          `Modified ${formatModified(file.modified)}`,
          `${file.lineCount} ${file.lineCount === 1 ? "line" : "lines"}`,
          formatSize(file.sizeBytes)
        ];

        return values.map(value => {
          const span = document.createElement("span");
          span.textContent = value;
          return span;
        });
      }

      function renderFileMeta(file) {
        fileMeta.replaceChildren(...buildMetaSpans(file));
      }

      function renderContent(file) {
        const markdownReady =
          typeof window.marked?.parse === "function" &&
          typeof window.DOMPurify?.sanitize === "function";

        if (file.isMarkdown && markdownReady) {
          try {
            fileContent.innerHTML = window.DOMPurify.sanitize(
              window.marked.parse(file.text)
            );
            fileContent.classList.remove("plain");
            return;
          } catch {
          }
        }

        fileContent.textContent = file.text;
        fileContent.classList.add("plain");
      }

      function filterFiles() {
        const query = search.value.trim().toLocaleLowerCase();

        let matches = 0;

        for (const row of rows) {
          const visible = !query || row.haystack.includes(query);

          row.item.hidden = !visible;
          if (visible) matches++;
        }

        emptyMessage.hidden = matches !== 0;
        emptyMessage.textContent = files.length === 0
          ? "No .md or .txt files found."
          : "No files match your search.";
      }

      function sortFiles() {
        const mode = sortBy.value;
        const direction = sortDirection.value === "desc" ? -1 : 1;

        const sorted = [...rows].sort((a, b) => {
          let comparison = 0;

          switch (mode) {
            case "name": {
              const aName = a.file.title || a.file.path.split("/").pop();
              const bName = b.file.title || b.file.path.split("/").pop();
              comparison = aName.localeCompare(
                bName,
                undefined,
                {sensitivity: "base", numeric: true}
              );
              break;
            }

            case "size":
              comparison =
                Number(a.file.sizeBytes || 0) - Number(b.file.sizeBytes || 0);
              break;

            case "modified": {
              const aTime = modifiedToMs(a.file.modified);
              const bTime = modifiedToMs(b.file.modified);
              const aValid = Number.isFinite(aTime);
              const bValid = Number.isFinite(bTime);

              if (!aValid && bValid) comparison = 1;
              else if (aValid && !bValid) comparison = -1;
              else if (aValid && bValid) comparison = aTime - bTime;
              break;
            }

            case "default":
            default:
              comparison = a.index - b.index;
          }

          return comparison * direction || a.index - b.index;
        });

        for (const row of sorted) list.appendChild(row.item);
        filterFiles();
      }

      function setSelected(index) {
        rows.forEach((row, rowIndex) => {
          row.item.classList.toggle("selected", rowIndex === index);
        });
      }

      function saveReaderScroll() {
        if (!viewer.hidden && currentIndex >= 0) {
          const file = files[currentIndex];
          if (file) readerScrollByPath.set(file.path, window.scrollY);
        }
      }

      function showFile(file, index, addHistoryEntry) {
        if (viewer.hidden) listScrollY = window.scrollY;

        currentIndex = index;
        setSelected(index);

        fileTitle.textContent = file.title || file.path.split("/").pop();
        filePath.textContent = file.path;
        renderFileMeta(file);
        renderContent(file);

        listView.hidden = true;
        viewer.hidden = false;

        if (addHistoryEntry) {
          history.pushState(
            {view: "reader", path: file.path},
            "",
            "#" + encodeURIComponent(file.path)
          );
        }

        requestAnimationFrame(() => {
          window.scrollTo(0, readerScrollByPath.get(file.path) || 0);
        });
      }

      function showList() {
        saveReaderScroll();
        viewer.hidden = true;
        listView.hidden = false;

        requestAnimationFrame(() => {
          window.scrollTo(0, listScrollY);

          if (currentIndex >= 0 && rows[currentIndex]) {
            rows[currentIndex].openButton.focus({preventScroll: true});
          }
        });
      }

      function backToList() {
        if (history.state?.view === "reader") {
          history.back();
        } else {
          showList();
        }
      }

      function restoreHistoryState(state) {
        saveReaderScroll();

        if (state?.view === "reader") {
          const index = files.findIndex(file => file.path === state.path);

          if (index !== -1) {
            showFile(files[index], index, false);
            return;
          }
        }

        showList();
      }

      for (const [index, file] of files.entries()) {
        const item = document.createElement("li");

        const openButton = document.createElement("button");
        openButton.type = "button";
        openButton.className = "file-open";
        openButton.setAttribute("aria-label", `Open ${file.path}`);

        const title = document.createElement("div");
        title.className = "item-title";
        title.textContent = file.title || file.path.split("/").pop();

        const path = document.createElement("div");
        path.className = "item-path";
        path.textContent = file.path;

        const meta = document.createElement("div");
        meta.className = "item-meta";
        meta.append(...buildMetaSpans(file));

        openButton.append(title, path, meta);
        openButton.addEventListener("click", () => {
          showFile(file, index, true);
        });

        item.appendChild(openButton);
        list.appendChild(item);

        const haystack =
          `${file.title} ${file.path} ${file.text}`.toLocaleLowerCase();

        rows.push({item, openButton, file, index, haystack});
      }

      sortFiles();

      search.addEventListener("input", debounce(filterFiles, 120));

      sortBy.addEventListener("change", sortFiles);
      sortDirection.addEventListener("change", sortFiles);

      document.querySelectorAll(".back").forEach(button => {
        button.addEventListener("click", backToList);
      });

      document.getElementById("scroll-top").addEventListener("click", () => {
        window.scrollTo({top: 0, behavior: "smooth"});
      });

      document.getElementById("scroll-bottom").addEventListener("click", () => {
        window.scrollTo({
          top: document.documentElement.scrollHeight,
          behavior: "smooth"
        });
      });

      let initialPath = null;
      if (location.hash) {
        try {
          initialPath = decodeURIComponent(location.hash.slice(1));
        } catch {
          initialPath = null;
        }
      }

      history.replaceState(
        {view: "list"},
        "",
        location.pathname + location.search
      );

      if (initialPath) {
        const index = files.findIndex(file => file.path === initialPath);

        if (index !== -1) {
          showFile(files[index], index, true);
        }
      }

      window.addEventListener("popstate", event => {
        restoreHistoryState(event.state);
      });
    });
  </script>
</body>

</html>

""".replace("$DATA_JSON", data_json)

Path("index.html").write_text(page, encoding="utf-8")
print("Generated index.html")

if skipped:
    limit_mb = MAX_FILE_BYTES // (1024 * 1024)
    print(f"Skipped {len(skipped)} file(s) larger than {limit_mb} MB:")
    for path in skipped:
        print(f"  {path}")
