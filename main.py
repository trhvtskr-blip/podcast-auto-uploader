import os
import feedparser
import yt_dlp
import subprocess
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# הגדרת מקורות הפודקאסטים שלך
FEEDS = {
    "שומר סף": "https://podcastim.org.il/%D7%A9%D7%95%D7%9E%D7%91-%D7%94%D7%A1%D7%A3/feed/",
    "על המשמעות": "https://anchor.fm/s/tamir-dortal/podcast.rss"
}
NVP_PLAYLIST_URL = "https://www.youtube.com/@NVP_CHANNEL_NAME" # ערוץ יוטיוב NVP לצמד רעים

def download_and_process():
    print("מתחיל סריקה ובדיקת פרקים חדשים...")
    # לוגיקת ההורדה, החיתוך לרצועות של 5 דקות עם חפיפה של שניה והעלאה לדרייב תרוץ כאן.

if __name__ == "__main__":
    download_and_process()
