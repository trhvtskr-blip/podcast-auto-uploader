import os
import re
import json
import requests
import subprocess
import xml.etree.ElementTree as ET
from pydub import AudioSegment

# --- הגדרות ---
OUTPUT_DIR = "/tmp/podcast_episodes"
os.makedirs(OUTPUT_DIR, exist_ok=True)

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

RSS_FEEDS = {
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Al_HaMashmaut": "https://feeds.buzzsprout.com/278171.rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "HaLiberal_Rafael": "https://anchor.fm/s/1152a1cbc/podcast/rss",
    "Ori_Melamed": "https://www.youtube.com/feeds/videos.xml?channel_id=UCW58qCgIswr2CptxU3YtZmQ",
}

HISTORY_FILE = os.path.join(OUTPUT_DIR, "seen_episodes.json")

def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_history(history):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()[:100]

def send_telegram_message(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Missing Telegram token/chat id, skipping message")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": text}, timeout=20)
    except Exception as e:
        print(f"Failed to send telegram message: {e}")

def send_audio_to_telegram(filepath, caption):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Missing Telegram token/chat id, skipping audio")
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendAudio"
    try:
        with open(filepath, "rb") as f:
            r = requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption}, files={"audio": f}, timeout=120)
        print(f"Telegram sendAudio status: {r.status_code}")
        return r.status_code == 200
    except Exception as e:
        print(f"Failed to send audio: {e}")
        return False

def split_audio(filepath, podcast_name, episode_title):
    try:
        audio = AudioSegment.from_file(filepath)
        duration_min = len(audio) / 1000 / 60
        print(f"Audio duration: {duration_min:.1f} min")
        # פחות מ-50 דקות - שולחים כקובץ אחד
        if duration_min < 50:
            return [filepath]
        # יותר ארוך - חותכים לחלקים של 45 דקות
        chunks = []
        chunk_len_ms = 45 * 60 * 1000
        base = os.path.splitext(filepath)[0]
        for i, start in enumerate(range(0, len(audio), chunk_len_ms)):
            chunk = audio[start:start + chunk_len_ms]
            chunk_path = f"{base} - Part {i+1}.mp3"
            chunk.export(chunk_path, format="mp3")
            chunks.append(chunk_path)
            print(f"Created chunk: {chunk_path}")
        return chunks
    except Exception as e:
        print(f"Failed to split audio: {e}")
        return [filepath]

def process_podcasts():
    history = load_history()
    for podcast_name, feed_url in RSS_FEEDS.items():
        print(f"\n=== Processing {podcast_name} ===")
        print(f"Feed: {feed_url}")
        try:
            resp = requests.get(feed_url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as e:
            print(f"Failed to fetch RSS for {podcast_name}: {e}")
            continue

        # תומך גם ב-RSS רגיל וגם ב-Atom של יוטיוב
        items = root.findall(".//item")
        if not items:
            # Atom - יוטיוב משתמש ב-Atom
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            items = root.findall("atom:entry", ns)
            is_atom = True
        else:
            is_atom = False
            ns = {}

        print(f"Found {len(items)} episodes")

        for item in items:
            try:
                if is_atom:
                    title_elem = item.find("atom:title", ns)
                    link_elem = item.find("atom:link", ns)
                    episode_title = title_elem.text if title_elem is not None else "Unknown"
                    video_url = link_elem.get("href") if link_elem is not None else None
                    audio_url = None
                else:
                    title_elem = item.find("title")
                    episode_title = title_elem.text if title_elem is not None else "Unknown"
                    enclosure = item.find("enclosure")
                    audio_url = enclosure.get("url") if enclosure is not None else None
                    video_url = None

                print(f"\nEpisode: {episode_title}")

                # לא לשלוח פרק שכבר שלחנו
                key = f"{podcast_name}::{episode_title}"
                if key in history:
                    print("Already sent, skipping")
                    continue

                safe_title = sanitize_filename(episode_title)
                local_filepath = os.path.join(OUTPUT_DIR, f"{podcast_name} - {safe_title}.mp3")

                # --- טיפול מיוחד רק לאורי מלמד ---
                if podcast_name == "Ori_Melamed":
                    if not video_url:
                        print("No video link for Ori Melamed, skipping")
                        continue
                    print(f"Downloading YouTube audio via yt-dlp: {video_url}")
                    # מוחקים קובץ ישן אם יש
                    if os.path.exists(local_filepath):
                        os.remove(local_filepath)
                    result = subprocess.run(
                        ["yt-dlp", "-x", "--audio-format", "mp3", "-o", local_filepath, video_url],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600
                    )
                    if not os.path.exists(local_filepath):
                        print(f"yt-dlp failed for Ori Melamed: {result.stderr.decode(errors='ignore')[:500]}")
                        continue
                    print(f"Downloaded: {local_filepath}")

                # --- כל שאר הפודקאסטים - הורדה רגילה מה-RSS ---
                else:
                    if not audio_url:
                        print("No audio enclosure, skipping")
                        continue
                    print(f"Downloading: {audio_url}")
                    r = requests.get(audio_url, timeout=120, headers={"User-Agent": "Mozilla/5.0"})
                    r.raise_for_status()
                    with open(local_filepath, "wb") as f:
                        f.write(r.content)
                    print(f"Downloaded: {local_filepath}")

                # חיתוך ושליחה - אותו דבר לכולם
                chunks = split_audio(local_filepath, podcast_name, episode_title)
                all_sent = True
                for idx, chunk_path in enumerate(chunks):
                    if len(chunks) > 1:
                        caption = f"{podcast_name} - {episode_title} (Part {idx+1}/{len(chunks)})"
                    else:
                        caption = f"{podcast_name} - {episode_title}"
                    ok = send_audio_to_telegram(chunk_path, caption)
                    if not ok:
                        all_sent = False
                    # ניקוי קובץ חלק אחרי שליחה
                    if chunk_path != local_filepath and os.path.exists(chunk_path):
                        os.remove(chunk_path)

                if os.path.exists(local_filepath):
                    os.remove(local_filepath)

                if all_sent:
                    history[key] = True
                    save_history(history)
                    print(f"Marked as sent: {key}")
                else:
                    print(f"Failed to send all chunks for: {episode_title}")

            except Exception as e:
                print(f"Error processing episode {episode_title if 'episode_title' in locals() else 'unknown'}: {e}")
                continue

if __name__ == "__main__":
    process_podcasts()
    print("\nDone.")
