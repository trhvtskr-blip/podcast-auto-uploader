import re
from pathlib import Path
from urllib.parse import urlparse
import requests
from playwright.sync_api import sync_playwright

POST_URLS = [
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=0dc9211c-81c6-42d2-9485-ed74fc9dcd1f",
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=dd963c0b-4d7f-4ba2-ac7f-ea6f9d6e3a51",
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=380dcdd2-6333-43c0-8561-31ca62daf77f",
]

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)


def download_file(url: str, index: int) -> bool:
    clean_url = url.split("?")[0]
    path = urlparse(clean_url).path.lower()

    if ".m3u8" in path:
        print("זוהה זרם HLS (.m3u8) — מדלג (לא קובץ ישיר).")
        return False

    ext = ".mp4"
    if ".webm" in path:
        ext = ".webm"
    elif ".mov" in path:
        ext = ".mov"

    output_path = OUTPUT_DIR / f"video_{index}{ext}"

    try:
        resp = requests.get(
            url,
            headers={
                "Referer": "https://jewishstatus.com/",
                "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
            },
            stream=True,
            timeout=60,
        )
        print(f"תשובת שרת: {resp.status_code} | סוג: {resp.headers.get('Content-Type', 'לא ידוע')}")

        if resp.status_code != 200:
            return False

        content_type = resp.headers.get("Content-Type", "").lower()
        if "video/" not in content_type and not any(x in path for x in (".mp4", ".webm", ".mov")):
            print("הקובץ לא זוהה כווידאו.")
            return False

        total = 0
        with open(output_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)
                    total += len(chunk)

        if total == 0:
            output_path.unlink(missing_ok=True)
            return False

        print(f"נשמר בהצלחה: {output_path} ({round(total / 1024 / 1024, 2)} MB)")
        return True

    except Exception as e:
        print(f"שגיאה בהורדה: {e}")
        return False


def main():
    found_media = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        def handle_response(response):
            url = response.url
            ct = response.headers.get("content-type", "").lower()
            lower = url.lower()
            if (
                "video/" in ct
                or any(ext in lower for ext in (".mp4", ".webm", ".mov", ".m3u8"))
                or "/storage/v1/object/" in lower
            ):
                if url not in found_media:
                    print(f"נמצאה קריאת מדיה ברשת: {url.split('?')[0][:140]}")
                    found_media.append(url)

        page.on("response", handle_response)

        for i, post_url in enumerate(POST_URLS, start=1):
            print(f"\n--- טוען סטטוס {i} ---")
            try:
                page.goto(post_url, wait_until="networkidle", timeout=45000)
                page.wait_for_timeout(4000)

                # בדיקה גם של תגיות video ב-DOM לאחר הרינדור
                srcs = page.eval_on_selector_all(
                    "video, video source",
                    "els => els.map(e => e.currentSrc || e.src).filter(Boolean)",
                )
                for src in srcs:
                    if src.startswith("http") and src not in found_media:
                        print(f"נמצא מקור בתגית video: {src.split('?')[0][:140]}")
                        found_media.append(src)

            except Exception as e:
                print(f"שגיאה בטעינת סטטוס {i}: {e}")

        browser.close()

    print(f"\nסה״כ כתובות שנאספו: {len(found_media)}")
    for idx, media_url in enumerate(found_media, start=1):
        print(f"\nניסיון הורדה {idx}: {media_url.split('?')[0]}")
        download_file(media_url, idx)


if __name__ == "__main__":
    main()
