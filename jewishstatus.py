
import re
import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BASE = "https://jewishstatus.com"

PROFILE = (
    BASE
    + "/profile/%D7%94%D7%A1%D7%98%D7%98%D7%95%D7%A1"
    + "-%D7%A9%D7%9C-%D7%95%D7%95%D7%9C%D7%95%D7%95%D7%90"
)

POSTS = {
    "טקסט": BASE + "/c/" + "הסטטוס-של-וועלווא"
    + "?post=0dc9211c-81c6-42d2-9485-ed74fc9dcd1f",

    "תמונה": BASE + "/c/" + "הסטטוס-של-וועלווא"
    + "?post=dd963c0b-4d7f-4ba2-ac7f-ea6f9d6e3a51",

    "סרטון": BASE + "/c/" + "הסטטוס-של-וועלווא"
    + "?post=380dcdd2-6333-43c0-8561-31ca62daf77f",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
}

session = requests.Session()
session.headers.update(HEADERS)

KEYWORDS = [
    "video", "mp4", "media", "storage",
    "signedurl", "publicurl", "download",
    "getpublicurl", "createSignedUrl",
    "stage", "status", "creator", "post",
    "content_url", "media_url", "video_url"
]

seen_files = set()


def title(text):
    print("\n" + "=" * 65)
    print(text)
    print("=" * 65)


def safe_get(url):
    try:
        return session.get(url, timeout=25)
    except Exception as e:
        print("שגיאת חיבור:", str(e))
        return None


def extract_assets(html):
    soup = BeautifulSoup(html, "html.parser")
    found = set()

    for tag in soup.find_all("script"):
        src = tag.get("src")
        if src:
            found.add(urljoin(BASE, src))

    for tag in soup.find_all("link"):
        href = tag.get("href", "")
        if href.endswith(".js"):
            found.add(urljoin(BASE, href))

    return found


def scan_js(url):
    if url in seen_files:
        return ""

    seen_files.add(url)
    response = safe_get(url)

    if response is None or response.status_code != 200:
        print("לא ניתן להוריד:", url)
        return ""

    js = response.text
    print("\nקובץ:", url.split("/")[-1])
    print("גודל:", len(js))

    # שמות טבלאות ופעולות
    patterns = {
        "טבלאות נתונים": r'\.from\(["\']([^"\']+)["\']\)',
        "פעולות RPC": r'\.rpc\(["\']([^"\']+)["\']',
        "אחסון": r'\.storage\.from\(["\']([^"\']+)["\']',
    }

    for label, pattern in patterns.items():
        matches = sorted(set(re.findall(pattern, js)))
        if matches:
            print("\n" + label + ":")
            for item in matches[:30]:
                print("  ", item)

    # קטעי קוד הקשורים לסרטונים ולמדיה
    lower = js.lower()
    positions = []

    for keyword in KEYWORDS:
        start = 0
        while True:
            pos = lower.find(keyword.lower(), start)
            if pos == -1:
                break
            positions.append((pos, keyword))
            start = pos + len(keyword)

    printed = set()

    for pos, keyword in positions:
        start = max(0, pos - 220)
        end = min(len(js), pos + 350)
        snippet = js[start:end]

        if snippet in printed:
            continue

        printed.add(snippet)

        # לא מדפיסים מפתחות או אסימוני גישה
        snippet = re.sub(
            r'(?i)(apikey|anonkey|access_token|authorization)'
            r'["\']?\s*[:=]\s*["\'][^"\']+["\']',
            r'\1: [מוסתר]',
            snippet
        )

        print("\nקטע הקשור ל-", keyword, ":")
        print(snippet[:600])

    # מציאת קובצי JavaScript נוספים שמוזכרים בקובץ
    chunks = set(re.findall(
        r'["\']([^"\']+\.js)["\']',
        js
    ))

    return js, chunks


def main():
    title("בדיקת סרטונים ב-JewishStatus")

    print("שלב 1: טעינת עמוד הפרופיל")

    response = safe_get(PROFILE)
    if response is None or response.status_code != 200:
        print("לא הצלחנו לפתוח את הפרופיל.")
        return

    assets = extract_assets(response.text)
    print("נמצאו קובצי JavaScript:", len(assets))

    title("שלב 2: סריקת קובצי האתר")

    # מתחילים בקבצים שמופיעים ישירות בעמוד
    queue = list(assets)
    scanned = 0
    max_files = 35

    while queue and scanned < max_files:
        url = queue.pop(0)

        if url in seen_files:
            continue

        result = scan_js(url)
        scanned += 1

        if not result:
            continue

        js, chunks = result

        # מוסיפים קובצי JS נוספים מאותה תיקיית assets
        for chunk in chunks:
            if chunk.startswith("http"):
                chunk_url = chunk
            else:
                chunk_url = urljoin(BASE + "/assets/", chunk)

            if chunk_url not in seen_files and chunk_url not in queue:
                queue.append(chunk_url)

    title("שלב 3: בדיקת שלושת הסטטוסים")

    for name, url in POSTS.items():
        print("\nסטטוס:", name)

        response = safe_get(url)

        if response is None:
            continue

        print("קוד תשובה:", response.status_code)

        html = response.text

        # מחפשים כתובות מדיה ב-HTML
        urls = set(re.findall(
            r'https?://[^"\'\s<>]+',
            html
        ))

        media = [
            u for u in urls
            if re.search(
                r'\.(mp4|m3u8|jpg|jpeg|png|webp)(\?|$)',
                u,
                re.I
            )
        ]

        if media:
            print("נמצאו כתובות מדיה:")
            for item in media:
                print(item[:300])
        else:
            print("לא נמצאו כתובות מדיה ב-HTML.")

        # בדיקת מידע מובנה
        soup = BeautifulSoup(html, "html.parser")

        for tag in soup.find_all("script", type="application/json"):
            content = tag.string or tag.get_text()
            if content:
                print("נמצא JSON מוטמע, אורך:", len(content))

    title("הבדיקה הסתיימה")
    print("מספר קובצי JS שנסרקו:", scanned)
    print("הבדיקה לא התחברה לחשבון ולא עקפה הגנות.")
    print("יש לשלוח את הלוג המלא לבדיקה.")


if __name__ == "__main__":
    main()
