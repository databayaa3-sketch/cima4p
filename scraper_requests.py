import json
import os
import re
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BASE_PAGE_TEMPLATE = os.getenv("BASE_PAGE_TEMPLATE", "https://y.cima4p.com/page/{page}/")
START_PAGE = int(os.getenv("START_PAGE", "1"))
MAX_PAGES = int(os.getenv("MAX_PAGES", "0"))  # 0 = حتى نهاية الصفحات المتاحة
MAX_ITEMS_PER_PAGE = int(os.getenv("MAX_ITEMS_PER_PAGE", "0"))  # 0 = كل الحلقات في الصفحة

TMDB_API_KEY = os.getenv("TMDB_API_KEY", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WATCH_BASE_URL = os.getenv("WATCH_BASE_URL", "").strip().rstrip("/")
NOTIFY_NEW_EPISODES = os.getenv("NOTIFY_NEW_EPISODES", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

AJAX_URL = "https://y.cima4p.com/wp-content/themes/cima2026/admin-ajax.php"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def log(msg: str):
    print(msg, flush=True)


def detect_language(text: str) -> str:
    if re.search(r"مدبلج(?:ة)?", text):
        return "مدبلج"
    if re.search(r"مترجم(?:ة)?", text):
        return "مترجم"
    return "عربي"


def extract_series_name(title: str) -> str:
    name = title.strip()
    name = re.sub(r"^(?:مسلسل|انمي|أنمي|برنامج)\s+", "", name)
    name = re.split(
        r"\s+(?:الحلقة|حلقة|الموسم|موسم|مدبلج(?:ة)?|مترجم(?:ة)?|عربي(?:ة)?|[Ss]\d{1,2}\s*[Ee]\d{1,4})\b",
        name,
        maxsplit=1,
    )[0]
    name = re.sub(
        r"\s+(?:الأولى|الثانية|الثالثة|الرابعة|الخامسة|السادسة|السابعة|الثامنة|التاسعة|العاشرة|الحادية عشر|الثانية عشر|الثالثة عشر|الرابعة عشر|الخامسة عشر|السادسة عشر|السابعة عشر)\s*$",
        "",
        name,
    )
    name = re.sub(r"\s+\d{1,2}$", "", name)
    return re.sub(r"\s+", " ", name).strip()


def parse_season_episode(title: str, url: str):
    season = None
    episode = None

    m_slug = re.search(r"[sS](\d{1,2})[eE](\d{1,4})", url)
    if m_slug:
        season = int(m_slug.group(1))
        episode = int(m_slug.group(2))

    if season is None:
        m_title_s = re.search(r"(?:الموسم|موسم)\s*(\d{1,2})", title)
        if m_title_s:
            season = int(m_title_s.group(1))
        else:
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
    if episode is None:
        episode = 0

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
    if r.status_code == 404:
        return [], True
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
            "series_name": extract_series_name(title),
            "url": href,
            "season": season,
            "episode": episode,
            "language": detect_language(full_text),
            "card_thumb": thumb,
        })
    return items, False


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


def fetch_tmdb_tv(series_name: str, api_key: str):
    if not series_name or not api_key:
        return None

    base_url = "https://api.themoviedb.org/3"
    img_base = "https://image.tmdb.org/t/p"
    queries = [
        {"query": series_name, "language": "ar-EG"},
        {"query": series_name, "language": "ar"},
        {"query": series_name},
    ]

    best = None
    for params in queries:
        params["api_key"] = api_key
        try:
            r = requests.get(f"{base_url}/search/tv", params=params, timeout=15)
            if not r.ok:
                continue
            results = r.json().get("results") or []
            if results:
                best = results[0]
                break
        except requests.RequestException:
            continue

    if not best:
        return None

    tv_id = best["id"]
    ar_data, en_data = {}, {}

    try:
        r_ar = requests.get(
            f"{base_url}/tv/{tv_id}",
            params={
                "api_key": api_key,
                "language": "ar",
                "append_to_response": "external_ids,content_ratings,credits,videos,images",
                "include_image_language": "ar,en,null",
            },
            timeout=20,
        )
        if r_ar.ok:
            ar_data = r_ar.json()
    except requests.RequestException:
        pass

    try:
        r_en = requests.get(
            f"{base_url}/tv/{tv_id}",
            params={"api_key": api_key, "language": "en-US", "append_to_response": "videos"},
            timeout=20,
        )
        if r_en.ok:
            en_data = r_en.json()
    except requests.RequestException:
        pass

    if not ar_data and not en_data:
        return None

    first_air_date = ar_data.get("first_air_date") or en_data.get("first_air_date")
    release_year = first_air_date[:4] if first_air_date else None

    rate = None
    ratings = (ar_data.get("content_ratings") or {}).get("results") or []
    for preferred in ("EG", "SA", "US"):
        match = next(
            (x.get("rating") for x in ratings if x.get("iso_3166_1") == preferred and x.get("rating")),
            None,
        )
        if match:
            rate = match
            break
    if not rate and ratings:
        rate = ratings[0].get("rating")

    origin_countries = ar_data.get("origin_country") or en_data.get("origin_country") or []
    country = ", ".join(origin_countries) if origin_countries else None

    genres_list = ar_data.get("genres") or en_data.get("genres") or []
    genres = ", ".join([g["name"] for g in genres_list if g.get("name")]) if genres_list else None
    category = genres_list[0]["name"] if genres_list else None

    networks = [
        {
            "id": n.get("id"),
            "name": n.get("name"),
            "logo_url": f"{img_base}/w300{n['logo_path']}" if n.get("logo_path") else None,
            "origin_country": n.get("origin_country"),
        }
        for n in (ar_data.get("networks") or en_data.get("networks") or [])
    ]

    logos = ((ar_data.get("images") or {}).get("logos")) or []
    logo_ar = next(
        (f"{img_base}/original{l['file_path']}" for l in logos if l.get("iso_639_1") == "ar" and l.get("file_path")),
        None,
    )
    logo_en = next(
        (f"{img_base}/original{l['file_path']}" for l in logos if l.get("iso_639_1") == "en" and l.get("file_path")),
        None,
    )

    def pick_trailer(videos_list):
        for v in videos_list or []:
            if v.get("site") == "YouTube" and v.get("type") == "Trailer" and v.get("key"):
                return f"https://www.youtube.com/watch?v={v['key']}"
        for v in videos_list or []:
            if v.get("site") == "YouTube" and v.get("key"):
                return f"https://www.youtube.com/watch?v={v['key']}"
        return None

    trailer_url = pick_trailer((ar_data.get("videos") or {}).get("results")) or pick_trailer(
        (en_data.get("videos") or {}).get("results")
    )

    seasons_summary = [
        {
            "season_number": s.get("season_number"),
            "name": s.get("name"),
            "episode_count": s.get("episode_count"),
            "air_date": s.get("air_date"),
            "poster_url": f"{img_base}/w500{s['poster_path']}" if s.get("poster_path") else None,
        }
        for s in (ar_data.get("seasons") or en_data.get("seasons") or [])
    ]

    cast_raw = ((ar_data.get("credits") or {}).get("cast")) or []
    cast_members = [
        {
            "id": c.get("id"),
            "name": c.get("name"),
            "character": c.get("character"),
            "profile_url": f"{img_base}/w185{c['profile_path']}" if c.get("profile_path") else None,
        }
        for c in cast_raw[:15]
    ]

    poster_path = ar_data.get("poster_path") or en_data.get("poster_path") or best.get("poster_path")
    backdrop_path = ar_data.get("backdrop_path") or en_data.get("backdrop_path") or best.get("backdrop_path")
    story_ar = ar_data.get("overview") or None
    story_en = en_data.get("overview") or None

    return {
        "release_year": release_year,
        "rate": rate,
        "language": ar_data.get("original_language") or en_data.get("original_language"),
        "country": country,
        "story": story_ar or story_en,
        "category": category,
        "tmdb_id": tv_id,
        "imdb_id": (ar_data.get("external_ids") or {}).get("imdb_id"),
        "release_date": first_air_date,
        "last_air_date": ar_data.get("last_air_date") or en_data.get("last_air_date"),
        "status": ar_data.get("status") or en_data.get("status"),
        "number_of_seasons": ar_data.get("number_of_seasons") or en_data.get("number_of_seasons"),
        "number_of_episodes": ar_data.get("number_of_episodes") or en_data.get("number_of_episodes"),
        "episode_run_time": ar_data.get("episode_run_time") or en_data.get("episode_run_time") or [],
        "tmdb_rating": round(float(ar_data.get("vote_average") or en_data.get("vote_average") or 0), 2),
        "votes": ar_data.get("vote_count") or en_data.get("vote_count") or 0,
        "genres": genres,
        "networks": networks,
        "title_ar": ar_data.get("name") or None,
        "title_en": en_data.get("name") or ar_data.get("original_name") or None,
        "story_ar": story_ar,
        "story_en": story_en,
        "tagline_ar": ar_data.get("tagline") or None,
        "tagline_en": en_data.get("tagline") or None,
        "mdb_cover_url": f"{img_base}/w500{poster_path}" if poster_path else None,
        "backdrop_url": f"{img_base}/w1280{backdrop_path}" if backdrop_path else None,
        "logo_en_url": logo_en,
        "logo_ar_url": logo_ar,
        "trailer_url": trailer_url,
        "seasons_summary": seasons_summary,
        "cast_members": cast_members,
    }


def sb_headers(prefer: str = "return=representation,resolution=merge-duplicates"):
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": prefer,
    }


def upsert_series(payload: dict) -> int | None:
    if not SUPABASE_URL or not SUPABASE_KEY:
        return None

    patch_payload = {k: v for k, v in payload.items() if k != "section_type"}
    tmdb_id = payload.get("tmdb_id")

    if tmdb_id:
        r_get = requests.get(
            f"{SUPABASE_URL}/rest/v1/series",
            headers=sb_headers("return=representation"),
            params={"tmdb_id": f"eq.{tmdb_id}", "select": "id", "limit": 1},
            timeout=20,
        )
        if r_get.ok and r_get.json():
            series_id = r_get.json()[0]["id"]
            requests.patch(
                f"{SUPABASE_URL}/rest/v1/series?id=eq.{series_id}",
                headers=sb_headers("return=minimal"),
                json=patch_payload,
                timeout=20,
            )
            return series_id

        r = requests.post(
            f"{SUPABASE_URL}/rest/v1/series?on_conflict=tmdb_id",
            headers=sb_headers(),
            json=payload,
            timeout=20,
        )
        if r.ok and r.json():
            return r.json()[0]["id"]

    parsed = payload.get("parsed_title")
    if parsed:
        r_get = requests.get(
            f"{SUPABASE_URL}/rest/v1/series",
            headers=sb_headers("return=representation"),
            params={"parsed_title": f"eq.{parsed}", "select": "id", "limit": 1},
            timeout=20,
        )
        if r_get.ok and r_get.json():
            series_id = r_get.json()[0]["id"]
            requests.patch(
                f"{SUPABASE_URL}/rest/v1/series?id=eq.{series_id}",
                headers=sb_headers("return=minimal"),
                json=patch_payload,
                timeout=20,
            )
            return series_id

    r_ins = requests.post(
        f"{SUPABASE_URL}/rest/v1/series",
        headers=sb_headers(),
        json=payload,
        timeout=20,
    )
    if r_ins.ok and r_ins.json():
        return r_ins.json()[0]["id"]

    log(f"[WARN] series upsert failed: {r_ins.status_code} {r_ins.text[:200]}")
    return None


def _normalize_links(links) -> str:
    if isinstance(links, str):
        try:
            links = json.loads(links)
        except Exception:
            return links.strip()
    if not isinstance(links, list):
        return "[]"
    cleaned = [
        {
            "label": str((x or {}).get("label") or "").strip(),
            "href": str((x or {}).get("href") or "").strip(),
        }
        for x in links
        if isinstance(x, dict) and (x.get("href") or x.get("label"))
    ]
    return json.dumps(cleaned, ensure_ascii=False, sort_keys=True)


def upsert_episode(payload: dict) -> tuple[bool, bool]:
    """
    يرجع (is_new, links_updated):
    - is_new: True لو الحلقة أُضيفت لأول مرة
    - links_updated: True لو كانت موجودة وتم تحديث روابط التحميل/المشاهدة فقط
    """
    if not SUPABASE_URL or not SUPABASE_KEY:
        return False, False

    lang_val = str(payload.get("language") or "عربي")
    existing_row = None

    # 1) ابحث أولاً بنفس المسلسل + الموسم + الحلقة + اللغة
    r_get = requests.get(
        f"{SUPABASE_URL}/rest/v1/episodes",
        headers=sb_headers("return=representation"),
        params={
            "series_id": f"eq.{payload['series_id']}",
            "season_number": f"eq.{payload['season_number']}",
            "episode_number": f"eq.{payload['episode_number']}",
            "language": f"eq.{lang_val}",
            "select": "id,download_links,source_url,wp_post_id",
            "limit": 1,
        },
        timeout=20,
    )
    if r_get.ok and isinstance(r_get.json(), list) and r_get.json():
        existing_row = r_get.json()[0]

    # 2) احتياطي: لو لم توجد بالتركيبة السابقة، ابحث بـ source_url
    if not existing_row and payload.get("source_url"):
        r_src = requests.get(
            f"{SUPABASE_URL}/rest/v1/episodes",
            headers=sb_headers("return=representation"),
            params={
                "source_url": f"eq.{payload['source_url']}",
                "select": "id,download_links,source_url,wp_post_id",
                "limit": 1,
            },
            timeout=20,
        )
        if r_src.ok and isinstance(r_src.json(), list) and r_src.json():
            existing_row = r_src.json()[0]

    # لو الحلقة موجودة: قارن الروابط فقط وعدّل حقول التحميل/المشاهدة عند وجود تغيير
    if existing_row:
        ep_id = existing_row["id"]
        old_links_norm = _normalize_links(existing_row.get("download_links"))
        new_links_norm = _normalize_links(payload.get("download_links"))
        links_changed = old_links_norm != new_links_norm

        if not links_changed:
            return False, False

        patch_fields = {
            "download_links": payload.get("download_links") or [],
            "ajax_status": payload.get("ajax_status"),
            "ajax_preview": payload.get("ajax_preview"),
            "wp_post_id": payload.get("wp_post_id"),
        }
        if payload.get("source_url") and payload.get("source_url") != existing_row.get("source_url"):
            patch_fields["source_url"] = payload["source_url"]

        r_patch = requests.patch(
            f"{SUPABASE_URL}/rest/v1/episodes?id=eq.{ep_id}",
            headers=sb_headers("return=minimal"),
            json=patch_fields,
            timeout=20,
        )
        if r_patch.ok:
            return False, True
        log(f"[WARN] episode links patch failed (#{ep_id}): {r_patch.status_code} {r_patch.text[:200]}")
        return False, False

    # لو الحلقة جديدة تماماً: أضفها مرة واحدة
    r_ins = requests.post(
        f"{SUPABASE_URL}/rest/v1/episodes",
        headers=sb_headers(),
        json=payload,
        timeout=20,
    )
    if r_ins.ok:
        return True, False

    log(f"[WARN] episode insert failed: {r_ins.status_code} {r_ins.text[:200]}")
    return False, False


def notify_drama_subscribers(
    series_id: int,
    series_title: str,
    season: int,
    episode: int,
    lang: str,
    source_url: str,
):
    if not NOTIFY_NEW_EPISODES or not BOT_TOKEN or not SUPABASE_URL or not SUPABASE_KEY:
        return

    subs = []
    for tbl, params in (
        ("drama_subscriptions", {"select": "chat_id", "series_id": f"eq.{series_id}", "limit": 1000}),
        (
            "bot_subscriptions",
            {
                "select": "chat_id",
                "media_type": "eq.drama_series",
                "media_key": f"eq.{series_id}",
                "limit": 1000,
            },
        ),
    ):
        try:
            r = requests.get(
                f"{SUPABASE_URL}/rest/v1/{tbl}",
                headers=sb_headers("return=representation"),
                params=params,
                timeout=15,
            )
            if r.ok and isinstance(r.json(), list) and r.json():
                subs = r.json()
                break
        except requests.RequestException:
            continue

    chat_ids = list({int(x["chat_id"]) for x in subs if x.get("chat_id")})
    if not chat_ids:
        return

    watch_link = (
        f"{WATCH_BASE_URL}/watch.html?type=drama_series&id={series_id}"
        if WATCH_BASE_URL
        else source_url
    )
    text = (
        f"🔔 <b>حلقة جديدة!</b>\n"
        f"📺 المسلسل: <b>{series_title}</b>\n"
        f"🎞 الموسم {season} — الحلقة {episode} ({lang})\n"
        f'▶️ <a href="{watch_link}">مشاهدة الآن</a>'
    )

    tg_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    sent = 0
    for cid in chat_ids:
        try:
            resp = requests.post(
                tg_url,
                json={
                    "chat_id": cid,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": False,
                },
                timeout=15,
            )
            if resp.ok and resp.json().get("ok"):
                sent += 1
        except requests.RequestException:
            continue
    log(f"  [NOTIFY] series_id={series_id} S{season:02d}E{episode:02d} -> sent={sent}/{len(chat_ids)}")


def main():
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.5",
    })

    tmdb_cache: dict[str, dict | None] = {}
    series_id_cache: dict[str, int | None] = {}
    summary = []

    page = START_PAGE
    pages_processed = 0
    total_episodes_saved = 0
    total_new_episodes = 0
    total_updated_episodes = 0
    total_links_found = 0

    while True:
        if MAX_PAGES > 0 and pages_processed >= MAX_PAGES:
            log(f"[STOP] Reached MAX_PAGES={MAX_PAGES}")
            break

        page_url = BASE_PAGE_TEMPLATE.format(page=page)
        max_p_label = str(MAX_PAGES) if MAX_PAGES > 0 else "∞"
        log(f"=== [PAGE {page} | run {pages_processed + 1}/{max_p_label}] Fetching {page_url} ===")

        episodes, is_not_found = collect_episodes(session, page_url)
        if is_not_found or not episodes:
            log(f"[STOP] No more episodes at page {page} (404 or empty).")
            break

        if MAX_ITEMS_PER_PAGE > 0:
            episodes = episodes[:MAX_ITEMS_PER_PAGE]

        log(f"[PAGE {page}] Found {len(episodes)} episodes to process.")

        for idx, ep in enumerate(episodes, start=1):
            series_name = ep["series_name"]
            tmdb_hit = series_name in tmdb_cache
            if not tmdb_hit:
                tmdb_cache[series_name] = fetch_tmdb_tv(series_name, TMDB_API_KEY)
            tmdb_info = tmdb_cache[series_name] or {}
            tmdb_id = tmdb_info.get("tmdb_id")
            tmdb_status = f"TMDB#{tmdb_id}" if tmdb_id else "TMDB:MISS"
            if tmdb_hit:
                tmdb_status += "(cache)"

            poster = ep["card_thumb"]
            post_id = None
            ajax_status = None
            ajax_preview = None
            download_links = []

            try:
                r_ep = session.get(ep["url"], timeout=25)
                poster = extract_poster(r_ep.text, ep["url"], ep["card_thumb"])
                post_id = extract_post_id(r_ep.text)
                if post_id:
                    ajax_status, download_links, ajax_preview = fetch_download_links(
                        session, ep["url"], post_id
                    )
            except Exception as e:
                ajax_preview = f"error: {e}"

            series_payload = {
                "source_url": ep["url"],
                "parsed_title": series_name,
                "cover_url": poster,
                "language": ep["language"],
                **tmdb_info,
            }

            cache_key = f"{tmdb_id or 'none'}::{series_name}"
            if cache_key not in series_id_cache:
                series_id_cache[cache_key] = upsert_series(series_payload)
            series_id = series_id_cache[cache_key]

            is_new = False
            links_updated = False
            if series_id is not None:
                episode_payload = {
                    "series_id": series_id,
                    "wp_post_id": int(post_id) if post_id and post_id.isdigit() else None,
                    "title": ep["title"],
                    "season_number": ep["season"],
                    "episode_number": ep["episode"],
                    "language": ep["language"],
                    "source_url": ep["url"],
                    "poster_url": poster,
                    "download_links": download_links,
                    "ajax_status": ajax_status,
                    "ajax_preview": None if download_links else ajax_preview,
                }
                is_new, links_updated = upsert_episode(episode_payload)
                if is_new or links_updated:
                    total_episodes_saved += 1
                if links_updated:
                    total_updated_episodes += 1
                if is_new:
                    total_new_episodes += 1
                    display_title = (
                        tmdb_info.get("title_ar")
                        or tmdb_info.get("title_en")
                        or series_name
                    )
                    notify_drama_subscribers(
                        series_id=series_id,
                        series_title=display_title,
                        season=ep["season"],
                        episode=ep["episode"],
                        lang=ep["language"],
                        source_url=ep["url"],
                    )

            total_links_found += len(download_links)
            log(
                f"  [{idx}/{len(episodes)}] P{page} | S{ep['season']:02d}E{ep['episode']:02d} | "
                f"{series_name} ({ep['language']}) | {tmdb_status} | "
                f"post_id={post_id or 'NONE'} | ajax={ajax_status or '-'} | links={len(download_links)} | "
                f"new={int(is_new)} | upd={int(links_updated)} | saved_total={total_episodes_saved}"
            )

            summary.append({
                "page": page,
                "series_name": series_name,
                "series_id": series_id,
                "season": ep["season"],
                "episode": ep["episode"],
                "language": ep["language"],
                "is_new": is_new,
                "links_updated": links_updated,
                "links_count": len(download_links),
            })

        pages_processed += 1
        log(
            f"=== [PAGE {page} DONE] pages_done={pages_processed} | "
            f"new={total_new_episodes} | updated={total_updated_episodes} | "
            f"saved={total_episodes_saved} | links={total_links_found} ==="
        )
        page += 1

    log(
        f"[SUMMARY] pages={pages_processed}, new_episodes={total_new_episodes}, "
        f"updated_episodes={total_updated_episodes}, episodes={total_episodes_saved}, links={total_links_found}"
    )
    print(json.dumps({"total_processed": len(summary), "items": summary}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
