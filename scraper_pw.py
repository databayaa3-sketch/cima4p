import json
import os
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

PAGE_URL = os.getenv("PAGE_URL", "https://y.cima4p.com/page/1/")
MAX_ITEMS = int(os.getenv("MAX_ITEMS", "10"))


def detect_language(text: str) -> str:
    if "مدبلج" in text:
        return "مدبلج"
    if "مترجم" in text:
        return "مترجم"
    if "عربي" in text or "بالعربية" in text:
        return "عربي"
    return "غير محدد"


def parse_season_episode(title: str):
    season = None
    episode = None

    # S02E17 أو s2e5
    m = re.search(r"[Ss](\d{1,2})\s*[Ee](\d{1,3})", title)
    if m:
        season = int(m.group(1))
        episode = int(m.group(2))

    if season is None:
        m_s = re.search(r"(?:الموسم|موسم)\s*(\d{1,2})", title)
        if m_s:
            season = int(m_s.group(1))

    if episode is None:
        m_e = re.search(r"(?:الحلقة|حلقة)\s*(\d{1,3})", title)
        if m_e:
            episode = int(m_e.group(1))

    return season, episode


def extract_poster_url(html: str, base_url: str):
    soup = BeautifulSoup(html, "html.parser")
    poster_el = soup.select_one(".player-poster")
    if poster_el:
        style = poster_el.get("style", "")
        m = re.search(r"background-image\s*:\s*url\((['\"]?)(.*?)\1\)", style, re.I)
        if m and m.group(2):
            return urljoin(base_url, m.group(2).strip())

        img = poster_el.find("img")
        if img and img.get("src"):
            return urljoin(base_url, img["src"].strip())
    return None


def collect_episode_cards(page, base_url: str):
    cards = page.evaluate(
        """() => {
            const selectors = [
                'article a[href*="/video/"]',
                '.video-card a[href]',
                '.movie-card a[href]',
                '.post a[href*="/video/"]',
                'a[href*="/video/"]'
            ];
            const seen = new Set();
            const items = [];
            for (const sel of selectors) {
                for (const a of document.querySelectorAll(sel)) {
                    const href = a.href;
                    if (!href || !href.includes('/video/') || seen.has(href)) continue;
                    seen.add(href);
                    const container = a.closest('article, .card, .item, .box, .post, li') || a;
                    const text = (container.innerText || a.innerText || '').trim();
                    const title = (a.getAttribute('title') || a.innerText || text.split('\\n')[0] || '').trim();
                    const img = container.querySelector('img');
                    const thumb = img ? (img.dataset.src || img.src || '') : '';
                    items.push({ url: href, title, text, thumb });
                }
            }
            return items;
        }"""
    )
    normalized = []
    for c in cards:
        url = urljoin(base_url, c["url"])
        full_text = f"{c.get('title', '')} {c.get('text', '')}".strip()
        season, episode = parse_season_episode(full_text)
        normalized.append({
            "title": c.get("title") or url,
            "url": url,
            "season": season,
            "episode": episode,
            "language": detect_language(full_text),
            "card_thumb": c.get("thumb") or None,
        })
    return normalized


def scrape_episode(page, item: dict):
    captured_ajax = []

    def on_response(response):
        if "mwp_generate_video_download_link" in response.url:
            try:
                body = response.text()
            except Exception:
                body = ""
            captured_ajax.append({
                "url": response.url,
                "status": response.status,
                "body": body,
            })

    page.on("response", on_response)
    try:
        page.goto(item["url"], wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(1500)

        html = page.content()
        poster = extract_poster_url(html, item["url"])
        if poster:
            item["poster"] = poster
        elif item.get("card_thumb"):
            item["poster"] = item["card_thumb"]

        # محاولة الضغط على زر التحميل
        btn = page.locator(".download-el").first
        download_links = []
        if btn.count() > 0:
            btn.scroll_into_view_if_needed()
            btn.click(timeout=10000)
            page.wait_for_timeout(2500)

            # استخراج الروابط من الـ DOM بعد الكليك
            dom_links = page.evaluate(
                """() => Array.from(document.querySelectorAll('.generated-links a[href], .downlink a[href]'))
                    .map(a => ({ label: (a.innerText || '').trim(), href: a.href }))"""
            )
            download_links.extend(dom_links)

            # استخراج الروابط من رد AJAX الملتقط لو لم تظهر في DOM
            for ajax in captured_ajax:
                soup = BeautifulSoup(ajax["body"], "html.parser")
                for a in soup.find_all("a", href=True):
                    entry = {"label": a.get_text(strip=True), "href": a["href"]}
                    if entry not in download_links:
                        download_links.append(entry)

        item["download_links"] = download_links
        item["ajax_responses"] = captured_ajax
        item["status"] = "ok" if download_links else "no_links"
    except Exception as e:
        item["status"] = "error"
        item["error"] = str(e)
    finally:
        page.remove_listener("response", on_response)

    return item


def main():
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            locale="ar-EG",
        )
        page = context.new_page()

        print(f"[1] Opening catalog: {PAGE_URL}")
        page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_timeout(2000)

        episodes = collect_episode_cards(page, PAGE_URL)
        print(f"[2] Found {len(episodes)} episode links.")

        if MAX_ITEMS > 0:
            episodes = episodes[:MAX_ITEMS]

        for idx, ep in enumerate(episodes, start=1):
            print(f"[{idx}/{len(episodes)}] {ep['title']} -> {ep['url']}")
            data = scrape_episode(page, ep)
            print(f"    status={data['status']} | links={len(data.get('download_links', []))}")
            results.append(data)

        browser.close()

    with open("output.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    print(f"[DONE] Saved {len(results)} items to output.json")


if __name__ == "__main__":
    main()
