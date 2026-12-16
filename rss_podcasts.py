import os
import json
import re
import requests
import feedparser

TRACKS = "tracks"
HISTORY = "downloaded.json"

# --- כל הפודקאסטים שלך - RSS ---
RSS_FEEDS = {
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "HaLiberal": "https://anchor.fm/s/1152a1cbc/podcast/rss",
    "Al_HaMashmaut": "https://feeds.buzzsprout.com/278171.rss",
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Ori_Melamed": "https://anchor.fm/s/f5b254a8/podcast/rss",
    "Hayda": "https://feeds.megaphone.fm/POLTD6860225458",
    "HaKoteret": "https://www.omnycontent.com/d/playlist/de0f04c1-f777-4661-b029-af6d01426cad/026b5414-4254-4038-9761-af7a00e8707e/30c4e768-7d14-4c98-bb13-af7a00e87095/podcast.rss",
    "Besalon_Shel_Sharon": "https://feed.podbean.com/sharongaloffice/feed.xml",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}

def clean_name(text):
    text = re.sub(r'[\\/:*?"<>|]', '', text)
    return text.strip()[:100]

def load_history():
    if os.path.exists(HISTORY):
        try:
            with open(HISTORY, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except:
            return set()
    return set()

def save_history(history):
    with open(HISTORY, "w", encoding="utf-8") as f:
        json.dump(list(history), f, ensure_ascii=False, indent=2)

def main():
    os.makedirs(TRACKS, exist_ok=True)
    history = load_history()
    for name, url in RSS_FEEDS.items():
        print(f"--- Fetching RSS for: {name} ---")
        try:
            r = requests.get(url, timeout=30, headers=HEADERS)
            print(f"[{name}] requests status={r.status_code}, bytes={len(r.content)}")
            feed = feedparser.parse(r.content)
        except Exception as e:
            print(f"[RSS error] {name}: {e}")
            continue
        for entry in feed.entries[:2]:
            title = entry.get("title", "פרק")
            if title in history:
                print(f"Already downloaded: {title}")
                continue
            audio_url = ""
            if entry.get("enclosures"):
                audio_url = entry.enclosures[0].get("href", "")
            if not audio_url:
                audio_url = entry.get("link", "")
            print(f"Downloading RSS episode: {title}")
            try:
                resp = requests.get(audio_url, timeout=60, stream=True, headers=HEADERS)
                resp.raise_for_status()
                filename = f"{name} - {clean_name(title)}.mp3"
                path = os.path.join(TRACKS, filename)
                with open(path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                history.add(title)
                save_history(history)
                print(f"נשמר: {filename}")
            except Exception as e:
                print(f"[RSS error] {name}: {e}")

if __name__ == "__main__":
    main()
