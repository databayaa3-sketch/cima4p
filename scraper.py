import os
import sys
import requests
from bs4 import BeautifulSoup

EPISODE_URL = os.getenv("EPISODE_URL", "https://y.cima4p.com/video/byt-baba-s02e17/")
POST_ID = os.getenv("POST_ID", "252901")
AJAX_URL = "https://y.cima4p.com/wp-content/themes/cima2026/admin-ajax.php"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def main():
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.5",
    })

    print(f"[1] Fetching episode page: {EPISODE_URL}")
    try:
        r1 = session.get(EPISODE_URL, timeout=25)
        print(f"    Status: {r1.status_code} | Length: {len(r1.text)}")
        print(f"    Cookies received: {session.cookies.get_dict()}")
    except requests.RequestException as e:
        print(f"    Error fetching episode page: {e}")
        sys.exit(1)

    params = {
        "action": "mwp_generate_video_download_link",
        "post_id": POST_ID,
        "video_id": "null",
        "video_url": "null",
        "video_source": "custom",
    }

    ajax_headers = {
        "Accept": "text/html, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": EPISODE_URL,
    }

    print(f"[2] Calling AJAX endpoint for post_id={POST_ID}")
    try:
        r2 = session.get(AJAX_URL, params=params, headers=ajax_headers, timeout=25)
        print(f"    Status: {r2.status_code} | Length: {len(r2.text)}")
        print("    Raw response preview:")
        print(r2.text[:1000])

        # محاولة استخراج أي روابط داخل الرد
        soup = BeautifulSoup(r2.text, "html.parser")
        links = [a.get("href") for a in soup.find_all("a", href=True)]
        if links:
            print("\n[3] Extracted links:")
            for link in links:
                print(f"    - {link}")
        else:
            print("\n[3] No <a> links found in response.")

    except requests.RequestException as e:
        print(f"    Error calling AJAX: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
