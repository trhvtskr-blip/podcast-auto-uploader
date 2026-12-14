
import re
import json
import requests
from urllib.parse import urlparse, parse_qs

BASE = "https://jewishstatus.com"
ASSETS = BASE + "/assets/"

FILES = [
    "index-wfgM3JWC.js",
    "CreatorPage-BjFSpKM5.js",
    "ProfileView-CuG-bGIj.js",
    "TextStatus-DAfZRH_g.js",
    "StageMedia-DoD4AWgR.js",
    "storage-Dkj7o404.js",
    "supabase-CfOlKT_v.js",
]

POSTS = {
    "טקסט": "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=0dc9211c-81c6-42d2-9485-ed74fc9dcd1f",
    "תמונה": "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=dd963c0b-4d7f-4ba2-ac7f-ea6f9d6e3a51",
    "סרטון": "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=380dcdd2-6333-43c0-8561-31ca62daf77f",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PublicStatusCheck/1.0)"
}

session = requests.Session()
session.headers.update(HEADERS)


def section(title):
    print("\n" + "=" * 65)
    print(title)
    print("=" * 65)


def inspect_javascript():
    section("1. בדיקת קובצי JavaScript")

    all_js = ""

    for filename in FILES:
        print("\nבודק:", filename)

        try:
            response = session.get(ASSETS + filename, timeout=25)
            print("HTTP:", response.status_code)

            if response.status_code != 200:
                continue

            js = response.text
            all_js += "\n" + js
            print("גודל:", len(js), "תווים")

            patterns = {
                "כתובות Supabase": r'https?://[a-zA-Z0-9.-]+\.supabase\.co',
                "מפתחות ציבוריים אפשריים": r'(?:anonKey|supabaseKey|publishableKey)\s*[:=]\s*["\']([^"\']+)',
                "שמות טבלאות": r'\.from\(["\']([^"\']+)["\']\)',
                "פעולות RPC": r'\.rpc\(["\']([^"\']+)["\']',
                "שמות אחסון": r'\.storage\.from\(["\']([^"\']+)["\']',
            }

            for label, pattern in patterns.items():
                matches = sorted(set(re.findall(pattern, js, re.I)))
                if matches:
                    print("\n" + label + ":")
                    for match in matches[:20]:
                        print(" -", match[:180])

        except Exception as error:
            print("שגיאה:", str(error))

    return all_js


def inspect_profile():
    section("2. בדיקת עמוד הפרופיל")

    url = (
        BASE
        + "/profile/%D7%94%D7%A1%D7%98%D7%98%D7%95%D7%A1"
        + "-%D7%A9%D7%9C-%D7%95%D7%95%D7%9C%D7%95%D7%95%D7%90"
    )

    try:
        response = session.get(url, timeout=25)
        print("HTTP:", response.status_code)
        print("כתובת סופית:", response.url)
        print("גודל HTML:", len(response.text))

        for word in ["supabase", "status", "creator", "post"]:
            print(word, ":", word.lower() in response.text.lower())

    except Exception as error:
        print("שגיאה:", str(error))


def inspect_posts():
    section("3. בדיקת שלושת הסטטוסים")

    for name, url in POSTS.items():
        print("\n---", name, "---")

        try:
            response = session.get(url, timeout=25)
            print("HTTP:", response.status_code)
            print("כתובת סופית:", response.url)
            print("גודל HTML:", len(response.text))

            post_id = parse_qs(urlparse(url).query).get("post", [""])[0]
            print("מזהה סטטוס:", post_id)

            # מחפש בקוד העמוד הפניות אפשריות למדיה
            media_urls = set(re.findall(
                r'https?://[^"\'\s<>]+',
                response.text
            ))

            relevant = [
                item for item in media_urls
                if any(ext in item.lower() for ext in
                       [".mp4", ".jpg", ".jpeg", ".png", ".webp"])
            ]

            if relevant:
                print("קישורי מדיה שנמצאו:")
                for item in list(relevant)[:10]:
                    print(item[:250])
            else:
                print("לא נמצאו קישורי מדיה ב-HTML הראשוני")

        except Exception as error:
            print("שגיאה:", str(error))


def main():
    print("בדיקת JewishStatus")
    print("בדיקה ציבורית בלבד; ללא התחברות או עקיפת הגנות.")

    inspect_javascript()
    inspect_profile()
    inspect_posts()

    section("4. סיכום")
    print("הבדיקה הסתיימה.")
    print("יש לשלוח את הלוג המלא כדי שנוכל לזהות את דרך טעינת הסטטוסים.")


if __name__ == "__main__":
    main()
