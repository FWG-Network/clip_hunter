import json
import time
from pathlib import Path


PRIVATE_DIR = Path(__file__).resolve().parents[2] / "private"
TASTE_CACHE = PRIVATE_DIR / "taste_profile.json"
FOR_YOU_CACHE = PRIVATE_DIR / "for_you_cache.json"
TASTE_TTL = 6 * 60 * 60
FOR_YOU_TTL = 30 * 60


def _read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_favorites_items():
    try:
        import tiktok_favorites
        items = tiktok_favorites.fetch_favorites(limit=200)
        return items or [], tiktok_favorites.LAST_REPORT or {}
    except Exception as exc:
        return [], {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}


def build_taste_profile(items):
    try:
        import tiktok_favorites
        summary = tiktok_favorites.taste_summary(items)
    except Exception:
        summary = {"top_hashtags": [], "top_authors": [], "median_views": 0, "share_1m_plus": 0}

    examples = []
    for item in sorted(items, key=lambda x: int(x.get("playCount") or 0), reverse=True)[:15]:
        examples.append({
            "caption": str(item.get("text") or "").strip(),
            "views": int(item.get("playCount") or 0),
            "author": (item.get("authorMeta") or {}).get("name") or "",
            "url": item.get("webVideoUrl") or "",
        })
    return {
        "count": len(items),
        "top_tags": [{"tag": tag, "count": count} for tag, count in summary.get("top_hashtags", [])],
        "top_creators": [{"creator": creator, "count": count} for creator, count in summary.get("top_authors", [])],
        "median_views": summary.get("median_views", 0),
        "share_1m_plus": summary.get("share_1m_plus", 0),
        "examples": examples,
    }


def load_taste_profile(force=False):
    cached = _read_json(TASTE_CACHE)
    if not force and cached and time.time() - float(cached.get("cached_at", 0)) < TASTE_TTL:
        return cached.get("profile"), None

    items, report = get_favorites_items()
    if not items:
        if cached:
            return cached.get("profile"), report.get("error") or "Favorites unavailable"
        return None, report.get("error") or "Favorites unavailable"

    profile = build_taste_profile(items)
    try:
        import tiktok_private_links
        private_source = bool(tiktok_private_links.read_private_files(PRIVATE_DIR))
    except Exception:
        private_source = False
    profile["source"] = "private_download" if private_source else "favorites"
    _write_json(TASTE_CACHE, {"cached_at": time.time(), "profile": profile})
    return profile, None


def load_for_you(limit=40):
    cached = _read_json(FOR_YOU_CACHE)
    if cached and time.time() - float(cached.get("cached_at", 0)) < FOR_YOU_TTL:
        items = cached.get("items")
        if isinstance(items, list):
            return items[:limit], False

    try:
        from tiktok_search import fetch_for_you
        items = fetch_for_you(limit=min(limit, 40), timeout_ms=30000)
    except Exception as exc:
        return [], f"{type(exc).__name__}: {str(exc)[:300]}"
    _write_json(FOR_YOU_CACHE, {"cached_at": time.time(), "items": items})
    return items[:limit], None
