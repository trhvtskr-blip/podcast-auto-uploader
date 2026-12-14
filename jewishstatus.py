
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

PROFILE_URL = (
    "https://jewishstatus.com/profile/"
    "%D7%94%D7%A1%D7%98%D7%98%D7%95%D7%A1-%D7%A9%D7%9C-%D7%95%D7%95%D7%9C%D7%95%D7%95%D7%90"
)

def main():
    print("מתחיל לבדוק את JewishStatus...")

    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; StatusChecker/1.0)"
    }

    try:
        response = requests.get(
            PROFILE_URL,
            headers=headers,
            timeout=30
        )
        response.raise_for_status()

        html = response.text
        soup = BeautifulSoup(html, "html.parser")

        print("האתר נפתח בהצלחה")
        print("כותרת:", soup.title.get_text(strip=True) if soup.title else "לא נמצאה")
        print("גודל הדף:", len(html), "תווים")

        post_ids = sorted(set(re.findall(
            r'[?&]post=([0-9a-f-]{36})',
            html,
            re.IGNORECASE
        )))

        print("\nמזהי סטטוסים שנמצאו:", len(post_ids))
        for post_id in post_ids:
            print(post_id)

        media_urls = set(re.findall(
            r'https?://[^"\'\s<>]+?\.(?:mp4|webm|jpg|jpeg|png|webp)(?:\?[^"\'\s<>]*)?',
            html,
            re.IGNORECASE
        ))

        print("\nקובצי מדיה שנמצאו:", len(media_urls))
        for url in sorted(media_urls):
            print(url[:500])

        print("\nקובצי JavaScript:")
        for script in soup.find_all("script", src=True):
            print(urljoin(PROFILE_URL, script["src"]))

        print("\nבדיקה הסתיימה.")

    except Exception as error:
        print("שגיאה:", error)

if __name__ == "__main__":
    main()
