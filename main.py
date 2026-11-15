import os
import re
import feedparser
import requests

# קישורי RSS של הפודקאסטים (ניתן להחליף או להוסיף כל פיד RSS)
RSS_FEEDS = {
    "Gadi_Taub": "https://anchor.fm/s/13e72668/podcast/rss",          # גדי טאוב - שומר סף
    "Al_HaMashmaut": "https://anchor.fm/s/12224938/podcast/rss",      # תמיר דורטל - על המשמעות
    "Tzemed_Reim": "https://anchor.fm/s/e68049e4/podcast/rss",        # צמד רעים (NVP)
}

OUTPUT_DIR = "podcasts"
ARCHIVE_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")
MAX_EPISODES = 2  # מספר הפרקים האחרונים להורדה מכל פודקאסט

def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()

def load_downloaded():
    if not os.path.exists(ARCHIVE_FILE):
        return set()
    with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())

def save_downloaded(episode_id):
    with open(ARCHIVE_FILE, "a", encoding="utf-8") as f:
        f.write(episode_id + "\n")

def download_podcasts():
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)

    downloaded = load_downloaded()

    for podcast_name, feed_url in RSS_FEEDS.items():
        print(f"Checking feed: {podcast_name} ({feed_url})")
        feed = feedparser.parse(feed_url)

        if not feed.entries:
            print(f"Warning: No episodes found for {podcast_name}. Check RSS URL.")
            continue

        for entry in feed.entries[:MAX_EPISODES]:
            episode_id = entry.get("id") or entry.get("link") or entry.title
            if episode_id in downloaded:
                print(f"Already downloaded: {entry.title}")
                continue

            # איתור קובץ האודיו מתוך הפיד
            audio_url = None
            for link in entry.get("links", []):
                if "audio" in link.get("type", "") or link.get("href", "").endswith(".mp3"):
                    audio_url = link.get("href")
                    break

            if not audio_url:
                print(f"No audio URL found for: {entry.title}")
                continue

            safe_title = sanitize_filename(entry.title)
            filename = os.path.join(OUTPUT_DIR, f"{podcast_name} - {safe_title}.mp3")

            print(f"Downloading: {filename}...")
            try:
                response = requests.get(audio_url, stream=True, timeout=60)
                response.raise_for_status()
                with open(filename, "wb") as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)
                save_downloaded(episode_id)
                print(f"Saved: {filename}")
            except Exception as e:
                print(f"Failed to download {entry.title}: {e}")

if __name__ == "__main__":
    print("Starting RSS podcast download process...")
    download_podcasts()
