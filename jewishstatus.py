
import os
import re
import html
import json
import mimetypes
from urllib.parse import urlparse, unquote
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ==========================================
# הגדרות
# ==========================================

PROFILE_URL = (
    "https://jewishstatus.com/profile/"
    "%D7%94%D7%A1%D7%98%D7%98%D7%95%D7%A1-%D7%A9%D7%9C-%D7%95%D7%95%D7%9C%D7%95%D7%95%D7%90"
)

POST_URLS = [
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא"
    "?post=0dc9211c-81c6-42d2-9485-ed74fc9dcd1f",

    "https://jewishstatus.com/c/הסטטוס-של-וועלווא"
    "?post=dd963c0b-4d7f-4ba2-ac7f-ea6f9d6e3a51",

    "https://jewishstatus.com/c/הסטטוס-של-וועלווא"
    "?post=380dcdd2-6333-43c0-8561-31ca62daf77f",
]

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13) "
        "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,"
              "application/xml;q=0.9,*/*;q=0.8",
}

session = requests.Session()
session.headers.update(HEADERS)

found_urls = set()
checked_files = set()


def title(text):
    print("\n" + "=" * 65)
    print(text)
    print("=" * 65)


def get_page(url):
    try:
        response = session.get(url, timeout=30)
        print(f"עמוד: HTTP {response.status_code}")
        return response.text if response.status_code == 200 else ""
    except Exception as error:
        print("שגיאה בטעינת עמוד:", error)
        return ""


def add_candidate(url, source):
    url = html.unescape(url.strip())
    url = url.replace("\\/", "/")
    url = url.replace("\\u0026", "&")
    url = unquote(url)

    if not url.startswith("http"):
        return

    lower = url.lower()

    # מחפשים קובצי וידאו או קובצי אחסון
    is_video = (
        ".mp4" in lower
        or ".mov" in lower
        or ".webm" in lower
        or ".m3u8" in lower
        or "/storage/v1/object/" in lower
    )

    if is_video:
        found_urls.add(url)
        print(f"נמצאה כתובת אפשרית ({source}):")
        print(url.split("?")[0][:180])


def scan_text(text, source):
    if not text:
        return

    # כתובות אינטרנט מלאות
    pattern = r'https?://[^"\'\s<>`]+'
    for match in re.findall(pattern, text):
        add_candidate(match.rstrip("),;"), source)


def scan_html(page, source):
    if not page:
        return

    soup = BeautifulSoup(page, "html.parser")

    # תגיות וידאו
    for tag in soup.find_all(["video", "source"]):
        for attribute in ["src", "data-src", "poster"]:
            value = tag.get(attribute)
            if value:
                add_candidate(value, source + " video-tag")

    # קישורים ומטא-דאטה
    for tag in soup.find_all(["a", "meta"]):
        for attribute in ["href", "content"]:
            value = tag.get(attribute)
            if value:
                add_candidate(value, source + " html")

    # סריקה כללית
    scan_text(page, source + " HTML")


def scan_javascript(page_url):
    title("סריקת קובצי JavaScript")

    page = get_page(page_url)
    if not page:
        return

    soup = BeautifulSoup(page, "html.parser")

    script_urls = []
    for script in soup.find_all("script"):
        src = script.get("src")
        if src:
            if src.startswith("/"):
                src = "https://jewishstatus.com" + src
            elif src.startswith("http"):
                pass
            else:
                src = "https://jewishstatus.com/" + src
            script_urls.append(src)

    # מאתרים גם קובצי JS שהאתר מפנה אליהם מתוך קובץ הכניסה
    for script_url in script_urls:
        try:
            response = session.get(script_url, timeout=30)
            if response.status_code != 200:
                continue

            js = response.text
            print(f"JS נטען: {urlparse(script_url).path}")

            scan_text(js, "JavaScript")

            # שמות קובצי JS נוספים שמופיעים בקובץ
            chunks = re.findall(
                r'["\']([^"\']+\.js)["\']',
                js
            )

            for chunk in chunks:
                if chunk.startswith("http"):
                    chunk_url = chunk
                else:
                    chunk_url = (
                        "https://jewishstatus.com/"
                        + chunk.lstrip("/")
                    )

                if any(word in chunk.lower() for word in [
                    "creator", "profile", "stage", "storage",
                    "status", "viewer", "supabase", "media"
                ]):
                    script_urls.append(chunk_url)

        except Exception as error:
            print("לא ניתן לקרוא קובץ JS:", error)

    # מורידים רק קבצים רלוונטיים, עד 35 קבצים
    relevant = []
    for url in script_urls:
        if any(word in url.lower() for word in [
            "creator", "profile", "stage", "storage",
            "status", "viewer", "supabase", "media",
            "usecreator"
        ]):
            if url not in relevant:
                relevant.append(url)

    for url in relevant[:35]:
        try:
            response = session.get(url, timeout=30)
            if response.status_code == 200:
                print(f"נבדק: {urlparse(url).path}")
                scan_text(response.text, "קובץ JS")
        except Exception as error:
            print("שגיאה בקובץ JS:", error)


def download_video(url, number):
    if url in checked_files:
        return

    checked_files.add(url)

    print("\nמנסה להוריד קובץ מספר", number)

    try:
        response = session.get(
            url,
            headers={"Referer": "https://jewishstatus.com/"},
            stream=True,
            timeout=60,
        )

        print("תשובת שרת:", response.status_code)
        print("סוג קובץ:", response.headers.get("Content-Type", "לא ידוע"))

        if response.status_code != 200:
            print("השרת לא אפשר הורדה.")
            return

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        path = urlparse(url).path.lower()

        if ".m3u8" in path or "mpegurl" in content_type:
            print("נמצא זרם HLS ולא קובץ MP4 ישיר.")
            print("לא מנסים לעקוף הגבלות או להוריד מקטעים.")
            return

        if (
            "video/" not in content_type
            and ".mp4" not in path
            and ".mov" not in path
            and ".webm" not in path
        ):
            print("הכתובת לא זוהתה כקובץ וידאו. לא שומרים אותה.")
            return

        filename = f"video_{number}.mp4"
        if ".webm" in path:
            filename = f"video_{number}.webm"
        elif ".mov" in path:
            filename = f"video_{number}.mov"

        output_path = OUTPUT_DIR / filename

        total = 0
        with open(output_path, "wb") as file:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if chunk:
                    file.write(chunk)
                    total += len(chunk)

        if total == 0:
            output_path.unlink(missing_ok=True)
            print("הקובץ שהתקבל ריק.")
            return

        print("ההורדה הצליחה!")
        print("נשמר:", output_path)
        print("גודל:", round(total / 1024 / 1024, 2), "MB")

    except Exception as error:
        print("שגיאה בהורדה:", error)


# ==========================================
# הפעלה
# ==========================================

title("מתחילים ניסיון הורדת סרטונים מ-JewishStatus")

print("שלב 1: בדיקת עמוד הפרופיל")
profile = get_page(PROFILE_URL)
scan_html(profile, "פרופיל")

print("\nשלב 2: בדיקת קישורי הסטטוסים")
for index, post_url in enumerate(POST_URLS, start=1):
    print(f"\nבדיקת סטטוס {index}")
    page = get_page(post_url)
    scan_html(page, f"סטטוס {index}")

print("\nשלב 3: סריקת קובצי האתר")
scan_javascript(PROFILE_URL)

print("\nשלב 4: סיכום כתובות שנמצאו")
print("מספר כתובות אפשריות:", len(found_urls))

if found_urls:
    for index, url in enumerate(sorted(found_urls), start=1):
        print(f"\nכתובת אפשרית {index}: {url.split('?')[0]}")
        download_video(url, index)
else:
    print("לא נמצאו כתובות וידאו ישירות.")
    print("ייתכן שהאתר טוען את הסרטונים רק לאחר הרצת JavaScript.")
    print("לא בוצעה עקיפה של הגנות או התחברות.")

title("הבדיקה הסתיימה")
print("בדוק אם נוצרו קבצים בתיקייה downloads.")
