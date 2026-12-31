import json
import re
import sys
import urllib.request

UA = {"User-Agent": "Mozilla/5.0"}

def get(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)

def tweet_id(url):
    s = url.strip()
    if re.fullmatch(r"\d+", s):
        return s
    m = re.search(r"/status(?:es)?/(\d+)", s)
    if not m:
        raise ValueError("No tweet ID found in input")
    return m.group(1)

def get_video_links(url):
    tid = tweet_id(url)
    meta = json.load(get("https://cdn.syndication.twimg.com/tweet-result?id=" + tid + "&lang=en&token=web"))
    variants = [v for m in meta.get("mediaDetails", [])
                for v in m.get("video_info", {}).get("variants", [])]
    links = []
    for v in variants:
        if v.get("content_type") != "video/mp4":
            continue
        size = re.search(r"/(\d+)x(\d+)/", v["url"])
        links.append({"url": v["url"], "width": int(size.group(1)) if size else 0,
                      "height": int(size.group(2)) if size else 0, "bitrate": v.get("bitrate", 0)})
    if not links:
        raise ValueError("No downloadable MP4 found in this tweet")
    links.sort(key=lambda x: (x["height"], x["bitrate"]), reverse=True)
    return tid, links

def main(url):
    tid, links = get_video_links(url)
    print("Found " + str(len(links)) + " MP4 links (tweet " + tid + "):")
    for i, v in enumerate(links, 1):
        print(str(i) + ". " + str(v["height"]) + "p " + str(v["width"]) + "x" + str(v["height"]) +
              " " + format(v["bitrate"] / 1e6, ".1f") + "Mbps  " + v["url"])
    best = links[0]
    name = "x_" + tid + "_" + str(best["height"]) + "p.mp4"
    print("Downloading highest resolution: " + best["url"])
    for attempt in range(1, 4):
        try:
            with get(best["url"], 120) as r, open(name, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    got += len(chunk)
            if total and got != total:
                raise IOError("Incomplete file: " + str(got) + "/" + str(total) + " bytes")
            break
        except Exception as e:
            print("Download error (" + str(e) + "), retry " + str(attempt) + "/3", file=sys.stderr)
    else:
        raise SystemExit("Download failed")
    print("Saved: " + name)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else input("Tweet URL/ID: ").strip())
