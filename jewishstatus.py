
import re
import requests

BASE = "https://jewishstatus.com"
JS_URL = BASE + "/assets/index-wfgM3JWC.js"

headers = {
    "User-Agent": "Mozilla/5.0"
}

def main():
    print("בודק את קוד האתר...")

    try:
        r = requests.get(JS_URL, headers=headers, timeout=30)
        r.raise_for_status()
        js = r.text

        print("קובץ JavaScript נטען בהצלחה")
        print("גודל:", len(js), "תווים")

        patterns = [
            r'.{0,100}(?:api|graphql|supabase).{0,150}',
            r'.{0,100}(?:status|posts|media|video|image).{0,150}',
            r'.{0,100}(?:\.mp4|\.jpg|\.jpeg|\.png|\.webp).{0,150}',
        ]

        found = set()

        for pattern in patterns:
            for match in re.findall(pattern, js, re.IGNORECASE):
                found.add(match)

        print("\nקטעים מעניינים שנמצאו:")
        for item in sorted(found):
            print("\n", item[:300])

        print("\nבדיקה הסתיימה.")

    except Exception as e:
        print("שגיאה:", e)

if __name__ == "__main__":
    main()
