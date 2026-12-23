"""Read TikTok video links from private workspace exports."""

from pathlib import Path
import re

import httpx


PRIVATE_DIR = Path(__file__).resolve().parents[2] / "private"
URL_RE = re.compile(r"https?://(?:vm\.|www\.)?tiktok\.com/[^\s<>'\"]+", re.I)
CANONICAL_RE = re.compile(r"tiktok\.com/@([^/?#]+)/video/(\d+)", re.I)


def read_private_files(directory: Path | None = None) -> list[Path]:
    root = directory or PRIVATE_DIR
    if not root.exists():
        return []
    return sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in {
            ".txt", ".csv", ".json", ".html", ".htm", ".md"
        }
    )


def extract_links(text: str) -> list[str]:
    links = []
    for match in URL_RE.findall(text):
        link = match.rstrip(".,);]")
        if link not in links:
            links.append(link)
    return links


def read_private_links(directory: Path | None = None) -> list[str]:
    links = []
    for path in read_private_files(directory):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for link in extract_links(text):
            if link not in links:
                links.append(link)
    return links


def resolve_link(client: httpx.Client, link: str) -> dict | None:
    response = client.get(link, follow_redirects=True)
    response.raise_for_status()
    canonical = str(response.url)
    match = CANONICAL_RE.search(canonical)
    if not match:
        return None
    author, video_id = match.groups()
    return {
        "id": video_id,
        "webVideoUrl": f"https://www.tiktok.com/@{author}/video/{video_id}",
        "text": "",
        "textLanguage": "",
        "authorMeta": {"name": author, "nickName": author},
        "videoMeta": {"duration": 0, "coverUrl": ""},
        "playCount": 0,
        "diggCount": 0,
        "commentCount": 0,
        "createTimeISO": "",
        "hashtags": [],
    }


def fetch_private_links(directory: Path | None = None, timeout: float = 20.0) -> list[dict]:
    items = []
    seen = set()
    with httpx.Client(timeout=timeout, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for link in read_private_links(directory):
            try:
                item = resolve_link(client, link)
            except (httpx.HTTPError, RuntimeError):
                continue
            if item and item["id"] not in seen:
                seen.add(item["id"])
                items.append(item)
    return items
