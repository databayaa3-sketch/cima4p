import json
import os
import re
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

PAGE_URL = os.getenv("PAGE_URL", "https://y.cima4p.com/page/1/")
MAX_ITEMS = int(os.getenv("MAX_ITEMS", "10"))
AJAX_URL = "https://y.cima4p.com/wp-content/themes/cima2026/admin-ajax.php"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def detect_language(text: str) -> str:
    if "مدبلج" in text:
        return "مدبلج"
    if "مترجم" in text:
        return "مترجم"
    return "عربي"


def parse_season_episode(title: str, url: str):
    season = None
    episode = None

    # أولاً من الرابط (غالباً أدق مثل s02e17 أو e377)
    m_slug = re.search(r"[sS](\d{1,2})[eE](\d{1,4})", url)
    if m_slug:
        season = int(m_slug.group(1))
        episode = int(m_slug.group(2))

    # من العنوان لو الموسم لسه غير معروف
    if season is None:
        m_title_s = re.search(r"(?:الموسم|موسم)\s*(\d{1,2})", title)
        if m_title_s:
            season = int(m_title_s.group(1))
        else:
            # مثال: "مسلسل بيت بابا 2 الحلقة 17"
            m_num_after_series = re.search(r"^.+?\s+(\d{1,2})\s+(?:الحلقة|حلقة)", title)
            if m_num_after_series:
                season = int(m_num_after_series.group(1))

    if episode is None:
        m_ep = re.search(r"(?:الحلقة|حلقة)\s*(\d{1,4})", title)
        if m_ep:
            episode = int(m_ep.group(1))

    if episode is None:
        m_url_ep = re.search(r"(?:ep[-_]?|e)(\d{1,4})(?:/|$)", url, re.I)
        if m_url_ep:
            episode = int(m_url_ep.group(1))

    if season is None:
        season = 1

    return season, episode


def extract_post_id(html: str):
    patterns = [
        r"var\s+post_id\s*=\s*['\"]?(\d+)['\"]?",
        r"post_id\s*[:=]\s*['\"]?(\d+)['\"]?",
        r"data-post-id=['\"](\d+)['\"]",
    ]
    for pat in patterns:
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return None


def extract_poster(html: str, base_url: str, fallback: str | None):
    soup = BeautifulSoup(html, "html.parser")
    poster_el = soup.select_one(".player-poster")
    if poster_el:
        style = poster_el.get("style", "")
        m = re.search(r"background-image\s*:\s*url\((['\"]?)(.*?)\1\)", style, re.I)
        if m and m.group(2):
            return urljoin(base_url, m.group(2).strip())
    return fallback


def collect_episodes(session: requests.Session, page_url: str):
    r = session.get(page_url, timeout=25)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")

    seen = set()
    items = []
    for a in soup.select('a[href*="/video/"]'):
        href = urljoin(page_url, a.get("href", "").strip())
        if "/video/" not in href or href in seen:
            continue
        seen.add(href)

        container = a.find_parent(["article", "div", "li"]) or a
        title = (a.get("title") or a.get_text(" ", strip=True) or "").strip()
        if not title:
            continue

        img = container.find("img")
        thumb = None
        if img:
            thumb = img.get("data-src") or img.get("src")
            if thumb:
                thumb = urljoin(page_url, thumb.strip())

        full_text = f"{title} {container.get_text(' ', strip=True)}"
        season, episode = parse_season_episode(title, href)
        items.append({
            "title": title,
            "url": href,
            "season": season,
            "episode": episode,
            "language": detect_language(full_text),
            "card_thumb": thumb,
        })
    return items


def fetch_download_links(session: requests.Session, episode_url: str, post_id: str):
    params = {
        "action": "mwp_generate_video_download_link",
        "post_id": post_id,
        "video_id": "null",
        "video_url": "null",
        "video_source": "custom",
    }
    headers = {
        "Accept": "text/html, */*; q=0.01",
        "Accept-Language": "en-US,en;q=0.5",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": episode_url,
    }
    r = session.get(AJAX_URL, params=params, headers=headers, timeout=25)
    soup = BeautifulSoup(r.text, "html.parser")
    links = []
    for a in soup.select(".generated-links a[href], .downlink a[href], a[href]"):
        href = a.get("href", "").strip()
        if href and href != "#":
            links.append({
                "label": a.get_text(" ", strip=True) or "Download",
                "href": href,
            })
    return r.status_code, links, r.text[:300]


def main():
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.5",
    })

    episodes = collect_episodes(session, PAGE_URL)
    if MAX_ITEMS > 0:
        episodes = episodes[:MAX_ITEMS]

    results = []
    for ep in episodes:
        entry = {**ep, "post_id": None, "poster": ep["card_thumb"], "download_links": [], "ajax_status": None}
        try:
            r_ep = session.get(ep["url"], timeout=25)
            entry["poster"] = extract_poster(r_ep.text, ep["url"], ep["card_thumb"])
            post_id = extract_post_id(r_ep.text)
            entry["post_id"] = post_id

            if post_id:
                status, links, preview = fetch_download_links(session, ep["url"], post_id)
                entry["ajax_status"] = status
                entry["download_links"] = links
                if not links:
                    entry["ajax_preview"] = preview
        except Exception as e:
            entry["error"] = str(e)

        results.append(entry)

    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
