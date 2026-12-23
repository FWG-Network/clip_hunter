"""Read the logged-in TikTok account's Favorites (saved videos) with Playwright + cookies.

Same approach as tiktok_search.fetch_for_you(): headless Chromium, cookies from
TIKTOK_COOKIES, and interception of TikTok's own JSON API responses.
Items use the same shape as fetch_for_you() so the rest of the pipeline can reuse them.

fetch_favorites() pages through ALL saved videos. LAST_REPORT explains how the paging went.
"""
import datetime
import os
import re
import time
from collections import Counter

try:
    import tiktok_search as _ts
except ImportError:  # package-style import
    from . import tiktok_search as _ts

try:
    import tiktok_private_links as _private_links
except ImportError:
    from . import tiktok_private_links as _private_links

PROFILE_URL = 'https://www.tiktok.com/@%s'
BLOCK_WORDS = ('verify', 'captcha', 'puzzle', 'slider')
GENERIC_TAGS = {'fyp', 'foryou', 'foryoupage', 'fy', 'tiktok', 'viral', 'viralvideo', 'trending',
                'usa', 'creatorsearchinsights', 'xyzbca', 'capcut'}
SCROLL_JS = """() => {
  const els = Array.from(document.querySelectorAll('*')).filter(e => {
    const s = getComputedStyle(e);
    return (s.overflowY === 'auto' || s.overflowY === 'scroll') && e.scrollHeight > e.clientHeight + 50;
  });
  els.forEach(e => { e.scrollTop = e.scrollHeight; });
  window.scrollTo(0, document.documentElement.scrollHeight);
  return els.length;
}"""
LAST_REPORT = {}


def _i(x):
    try:
        return int(x)
    except Exception:
        return 0


def _norm(it):
    a = it.get('author') or {}
    if not isinstance(a, dict):
        a = {'uniqueId': str(a)}
    st = it.get('stats') or {}
    v = it.get('video') or {}
    uid = a.get('uniqueId') or ''
    vid = str(it.get('id') or '')
    text = it.get('desc') or ''
    iso = ''
    if it.get('createTime'):
        try:
            ts = datetime.datetime.fromtimestamp(_i(it['createTime']), datetime.timezone.utc)
            iso = ts.strftime('%Y-%m-%dT%H:%M:%S.000Z')
        except Exception:
            iso = ''
    names = [h['hashtagName'] for h in (it.get('textExtra') or [])
             if isinstance(h, dict) and h.get('hashtagName')]
    if not names:
        names = re.findall(r'#(\w+)', text)
    return {
        'id': vid,
        'webVideoUrl': 'https://www.tiktok.com/@%s/video/%s' % (uid, vid) if uid and vid else '',
        'text': text,
        'textLanguage': it.get('textLanguage') or '',
        'authorMeta': {'name': uid, 'nickName': a.get('nickname') or uid},
        'videoMeta': {'duration': v.get('duration'), 'coverUrl': v.get('cover') or ''},
        'playCount': _i(st.get('playCount')),
        'diggCount': _i(st.get('diggCount')),
        'commentCount': _i(st.get('commentCount')),
        'createTimeISO': iso,
        'hashtags': [{'name': n} for n in names],
    }


def is_organic(x):
    """False for ads/promo cards (no creator, 0 views) that show up in the For You feed."""
    return bool((x.get('authorMeta') or {}).get('name')) and _i(x.get('playCount')) > 0


def fetch_favorites(username=None, limit=200, timeout_ms=120000, max_scrolls=40):
    """Return up to `limit` saved videos of the logged-in account (newest saved first).

    Scrolls the Favorites grid until TikTok says there are no more pages (hasMore=False),
    `limit` is reached, or nothing new arrives. See LAST_REPORT for the paging details.
    """
    private_items = _private_links.fetch_private_links()
    if private_items:
        report = {
            'got': len(private_items),
            'ui_count': None,
            'stop': 'private_files',
            'has_more': False,
            'scrolls': 0,
            'containers': None,
            'seconds': 0,
            'error': '',
            'pages': [],
        }
        LAST_REPORT.clear()
        LAST_REPORT.update(report)
        return private_items[:limit]

    from playwright.sync_api import sync_playwright

    raw = os.environ.get('TIKTOK_COOKIES', '')
    if not raw:
        raise RuntimeError('TIKTOK_COOKIES is not set')
    cookies = _ts.parse_cookie_secret(raw)
    found, pages = {}, []
    st = {'armed': False, 'more': None}
    nav_err, stop, scrolls, containers, ui_count = '', 'not_started', 0, None, None
    t0 = time.time()
    t_end = t0 + timeout_ms / 1000.0

    def report():
        LAST_REPORT.clear()
        LAST_REPORT.update({'got': len(found), 'ui_count': ui_count, 'stop': stop, 'has_more': st['more'],
                            'scrolls': scrolls, 'containers': containers,
                            'seconds': round(time.time() - t0, 1), 'error': nav_err, 'pages': list(pages)})

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(locale='en-US', viewport={'width': 1280, 'height': 900})
            ctx.add_cookies(cookies)
            page = ctx.new_page()

            def on_response(resp):
                url = resp.url
                if not st['armed'] or 'item_list' not in url:
                    return
                path = url.split('?')[0].split('tiktok.com')[-1]
                if not (
                    path.endswith('/api/user/collect/item_list/')
                    or '/collect/item_list/' in path
                    or '/favorite/item_list/' in path
                ):
                    return
                rec = {'path': path, 'http': getattr(resp, 'status', None)}
                pages.append(rec)
                try:
                    data = resp.json()
                except Exception as e:
                    rec['err'] = '%s: %s' % (type(e).__name__, str(e)[:60])
                    return
                if not isinstance(data, dict):
                    rec['err'] = 'not a dict'
                    return
                lst = [it for it in (data.get('itemList') or []) if isinstance(it, dict) and it.get('id')]
                before = len(found)
                for it in lst:
                    found[str(it['id'])] = it
                more = data.get('hasMore')
                if more is not None:
                    st['more'] = bool(more)
                rec.update(n=len(lst), new=len(found) - before, more=more,
                           cursor=data.get('cursor'), status=data.get('statusCode', data.get('status_code')))

            page.on('response', on_response)

            def has_tab():
                try:
                    return page.locator('text=/^Favorites$/i').count() > 0
                except Exception:
                    return False

            def read_ui_count():
                try:
                    body = page.locator('body').inner_text(timeout=3000)
                except Exception:
                    return None
                for label in ('Favorites', 'Posts'):
                    m = re.search(r'%s\s*(\d[\d,]*)' % label, body, re.I)
                    if m:
                        return int(m.group(1).replace(',', ''))
                return None

            try:
                if username:
                    page.goto(PROFILE_URL % username.lstrip('@'), wait_until='domcontentloaded', timeout=30000)
                    page.wait_for_timeout(5000)
                else:
                    page.goto('https://www.tiktok.com/foryou', wait_until='domcontentloaded', timeout=30000)
                    page.wait_for_timeout(4000)
                    profile_link = page.get_by_role('link', name='Profile').first
                    if profile_link.count():
                        profile_link.click(timeout=8000)
                        page.wait_for_timeout(5000)
                if not has_tab():
                    profile_link = page.get_by_role('link', name='Profile').first
                    if profile_link.count():
                        profile_link.click(timeout=8000)
                        page.wait_for_timeout(5000)
                st['armed'] = True
                page.locator('text=/^Favorites$/i').first.click(timeout=10000)
                page.wait_for_timeout(3000)
                ui_count = read_ui_count()
                stop, stale, probes = 'max_scrolls', 0, 0
                while scrolls < max_scrolls:
                    if len(found) >= limit:
                        stop = 'limit'
                        break
                    if time.time() > t_end:
                        stop = 'timeout'
                        break
                    if st['more'] is False:
                        if ui_count and len(found) < ui_count and probes < 2:
                            probes += 1  # TikTok says "no more" but the page shows a higher count: check twice
                        else:
                            stop = 'no_more'
                            break
                    scrolls += 1
                    before, n_pages = len(found), len(pages)
                    try:
                        containers = page.evaluate(SCROLL_JS)
                    except Exception:
                        pass
                    try:
                        page.mouse.move(640, 450)
                        page.mouse.wheel(0, 3000)
                    except Exception:
                        pass
                    try:
                        page.locator('a[href*="/video/"]').last.scroll_into_view_if_needed(timeout=2000)
                    except Exception:
                        pass
                    wait_end = time.time() + 6.0
                    while time.time() < wait_end and len(pages) == n_pages:
                        page.wait_for_timeout(300)
                    if len(found) == before and st['more'] is not False:
                        stale += 1
                        if stale >= 4:
                            stop = 'stale'
                            break
                        try:  # nudge: scroll up, then End key, to re-trigger lazy loading
                            page.mouse.wheel(0, -900)
                            page.wait_for_timeout(500)
                            page.keyboard.press('End')
                            page.wait_for_timeout(500)
                        except Exception:
                            pass
                    else:
                        stale = 0
                    page.wait_for_timeout(800)
            except Exception as e:
                nav_err = '%s: %s' % (type(e).__name__, str(e)[:120])
                stop = 'error'

            if not found:
                try:
                    body = page.locator('body').inner_text(timeout=3000)
                except Exception:
                    body = ''
                try:
                    title = page.title()
                except Exception:
                    title = ''
                blocked = any(w in body.lower() for w in BLOCK_WORDS)
                report()
                raise RuntimeError('no favorites captured | %s | stop=%s | url=%s | title=%s | captcha=%s | pages=%s | text=%s' % (
                    nav_err or 'no error', stop, page.url, title, blocked, pages[:3], body[:160].replace('\n', ' | ')))
        finally:
            browser.close()

    report()
    return [_norm(it) for it in list(found.values())[:limit]]


def taste_summary(items, top=10):
    """Quick taste profile: top hashtags/creators, median views, share of 1M+ videos."""
    tags, authors, views = Counter(), Counter(), []
    for x in items:
        tags.update(h for h in (w.lower() for w in re.findall(r'#(\w+)', x.get('text') or ''))
                    if h not in GENERIC_TAGS)
        name = (x.get('authorMeta') or {}).get('name')
        if name:
            authors[name] += 1
        views.append(_i(x.get('playCount')))
    views.sort()
    return {
        'count': len(items),
        'top_hashtags': tags.most_common(top),
        'top_authors': authors.most_common(5),
        'median_views': views[len(views) // 2] if views else 0,
        'share_1m_plus': round(sum(1 for v in views if v >= 1000000) / len(views), 2) if views else 0,
    }
