import os
import re
import zipfile
import smtplib
import subprocess
from email.message import EmailMessage
import feedparser
import requests

OUTPUT_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")

CHUNK_SECONDS = 255
OVERLAP_SECONDS = 1
BATCH_SIZE = 5

# ============================================================
# לא מנחשים RSS יותר! שולפים אותו מאפל לפי ID
# איך מוצאים ID? הקישור של אפל מסתיים ב- /id1595476982 -> ה-ID הוא 1595476982
# ============================================================
PODCASTS_CONFIG = [
    # נדב פרי - ID ידוע, יישלף מאפל אוטומטית (הוא על Acast, לא Podbean!)
    {"name": "Nadav_Perry", "apple_id": "1595476982", "known_feed": None},
    # הליברל - זה היחיד שהיה לך נכון
    {"name": "HaLiberal", "apple_id": "6797524026", "known_feed": "https://feeds.buzzsprout.com/2178304.rss"},
    # !!! תחליף את ה-XXXXXXXXXX ב-ID האמיתי מאפל !!!
    {"name": "Gadi_Taub", "apple_id": "XXXXXXXXXX", "known_feed": None},
    {"name": "Al_HaMashmaut", "apple_id": "XXXXXXXXXX", "known_feed": None},
    {"name": "Tzemed_Reim", "apple_id": "XXXXXXXXXX", "known_feed": None},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8",
}

def get_feed_from_itunes(apple_id):
    """שולף feedUrl אמיתי מאפל - לא מנחש"""
    if not apple_id or "XXX" in str(apple_id):
        return None
    try:
        print(f"  [iTunes] lookup id={apple_id} ...")
        r = requests.get(f"https://itunes.apple.com/lookup?id={apple_id}&entity=podcast", headers=HEADERS, timeout=20)
        data = r.json()
        if data.get("resultCount", 0) > 0:
            feed_url = data["results"][0].get("feedUrl")
            print(f"  [iTunes] feedUrl = {feed_url}")
            return feed_url
    except Exception as e:
        print(f"  [iTunes] ERROR: {e}")
    return None

def build_rss_feeds():
    """בונה את RSS_FEEDS מתוך ה-IDים - בלי ניחושים"""
    feeds = {}
    for p in PODCASTS_CONFIG:
        if p.get("known_feed"):
            feeds[p["name"]] = p["known_feed"]
            print(f"Using known_feed for {p['name']}: {p['known_feed']}")
        else:
            url = get_feed_from_itunes(p["apple_id"])
            if url:
                feeds[p["name"]] = url
            else:
                print(f"SKIP {p['name']} - אין Apple ID אמיתי. תמלא את ה-ID ב-PODCASTS_CONFIG")
    return feeds

# זה ייבנה אוטומטית בהרצה
RSS_FEEDS = {}

def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:100] or "episode"

def load_downloaded() -> set:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if not os.path.exists(DOWNLOADED_FILE):
        return set()
    with open(DOWNLOADED_FILE, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}

def save_downloaded(episode_id: str) -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(DOWNLOADED_FILE, "a", encoding="utf-8") as f:
        f.write(f"{episode_id}\n")

def get_audio_duration(file_path: str) -> float:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", file_path]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return 0.0
    try:
        return float(res.stdout.strip())
    except ValueError:
        return 0.0

def split_audio(input_file: str, chunks_folder: str, podcast_name: str, episode_title: str) -> list:
    os.makedirs(chunks_folder, exist_ok=True)
    duration = get_audio_duration(input_file)
    if duration <= 0:
        return []
    step = max(1, CHUNK_SECONDS - OVERLAP_SECONDS)
    chunks = []
    start = 0.0
    part_num = 1
    safe_pod = sanitize_filename(podcast_name)
    safe_ep = sanitize_filename(episode_title)
    while start < duration:
        out_path = os.path.join(chunks_folder, f"{safe_pod} - {safe_ep} - part_{part_num:02d}.mp3")
        cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-t", f"{CHUNK_SECONDS:.2f}", "-i", input_file, "-c:a", "libmp3lame", "-b:a", "128k", out_path]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            chunks.append(out_path)
        start += step
        part_num += 1
    return chunks

def send_chunk_batch_as_zip(podcast_name: str, episode_title: str, batch_files: list, batch_idx: int, total_batches: int) -> bool:
    smtp_server = os.environ.get("SMTP_SERVER", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    email_user = os.environ.get("EMAIL_USER")
    email_pass = os.environ.get("EMAIL_PASS")
    email_to = os.environ.get("EMAIL_TO") or email_user
    if not email_user or not email_pass or not email_to:
        print("Missing email credentials in environment variables.")
        return False
    safe_pod = sanitize_filename(podcast_name)
    safe_ep = sanitize_filename(episode_title)
    zip_path = os.path.join(OUTPUT_DIR, f"{safe_pod} - {safe_ep} - batch_{batch_idx}_of_{total_batches}.zip")
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fpath in batch_files:
                zf.write(fpath, arcname=os.path.basename(fpath))
        msg = EmailMessage()
        msg["Subject"] = f"[{podcast_name}] {episode_title} (Part {batch_idx}/{total_batches})"
        msg["From"] = email_user
        msg["To"] = email_to
        msg.set_content(f"Podcast: {podcast_name}\nEpisode: {episode_title}\nBatch: {batch_idx} of {total_batches}")
        with open(zip_path, "rb") as f:
            msg.add_attachment(f.read(), maintype="application", subtype="zip", filename=os.path.basename(zip_path))
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(email_user, email_pass)
            server.send_message(msg)
        print(f"Sent batch {batch_idx}/{total_batches} for {podcast_name} - {episode_title}")
        return True
    except Exception as e:
        print(f"Failed sending batch {batch_idx}/{total_batches}: {e}")
        return False
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass

def cleanup_temp_files(audio_file: str, chunks: list, chunks_folder: str) -> None:
    for p in chunks:
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    if os.path.exists(chunks_folder):
        try:
            os.rmdir(chunks_folder)
        except OSError:
            pass
    if audio_file and os.path.exists(audio_file):
        try:
            os.remove(audio_file)
        except OSError:
            pass

def find_audio_url(entry) -> str:
    for enc in entry.get("enclosures", []) or []:
        href = enc.get("href") or enc.get("url")
        if href:
            return href
    for link in entry.get("links", []) or []:
        if "audio" in (link.get("type") or "") and link.get("href"):
            return link.get("href")
    return ""

def fetch_feed_smart(feed_url: str, podcast_name: str):
    try:
        # תיקון חשוב: allow_redirects=True - זה מה שפתר את ה-301 של Buzzsprout
        resp = requests.get(feed_url, headers=HEADERS, timeout=30, allow_redirects=True)
        print(f"[{podcast_name}] requests status={resp.status_code}, final_url={resp.url}, bytes={len(resp.content)}")
        if resp.status_code == 200 and resp.content:
            return feedparser.parse(resp.content)
    except Exception as req_err:
        print(f"[{podcast_name}] requests fallback due to: {req_err}")
    direct = feedparser.parse(feed_url)
    print(f"[{podcast_name}] direct feedparser status={getattr(direct, 'status', 'N/A')}, entries={len(direct.entries or [])}")
    return direct

def download_file(url: str, dest_path: str) -> bool:
    with requests.get(url, headers=HEADERS, stream=True, timeout=180, allow_redirects=True) as r:
        r.raise_for_status()
        with open(dest_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
    return os.path.exists(dest_path) and os.path.getsize(dest_path) > 0

def process_rss_feeds() -> None:
    global RSS_FEEDS
    RSS_FEEDS = build_rss_feeds()
    print(f"RSS_FEEDS resolved: {RSS_FEEDS}")
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    downloaded = load_downloaded()
    for podcast_name, feed_url in RSS_FEEDS.items():
        print(f"--- Fetching RSS for: {podcast_name} ---")
        try:
            feed = fetch_feed_smart(feed_url, podcast_name)
            entries = feed.entries or []
            if not entries:
                print(f"No entries found for {podcast_name}")
                continue
            for entry in entries[:2]:
                ep_id = entry.get("id") or entry.get("link") or entry.get("title")
                if not ep_id:
                    continue
                episode_id = f"rss:{podcast_name}:{ep_id}"
                episode_title = entry.get("title") or "Episode"
                if episode_id in downloaded:
                    print(f"Already downloaded: {episode_title}")
                    continue
                audio_url = find_audio_url(entry)
                if not audio_url:
                    print(f"No audio URL found for: {episode_title}")
                    continue
                print(f"Downloading RSS episode: {episode_title}")
                safe_title = sanitize_filename(episode_title)
                raw_audio = os.path.join(OUTPUT_DIR, f"{podcast_name} - {safe_title}.mp3")
                chunks_folder = os.path.join(OUTPUT_DIR, safe_title)
                chunks = []
                try:
                    if not download_file(audio_url, raw_audio):
                        print(f"Download failed for: {episode_title}")
                        continue
                    chunks = split_audio(raw_audio, chunks_folder, podcast_name, episode_title)
                    if chunks:
                        batches = [chunks[i:i + BATCH_SIZE] for i in range(0, len(chunks), BATCH_SIZE)]
                        total_batches = len(batches)
                        success_all = True
                        for idx, batch in enumerate(batches, start=1):
                            sent = send_chunk_batch_as_zip(podcast_name, episode_title, batch, idx, total_batches)
                            if not sent:
                                success_all = False
                        if success_all:
                            save_downloaded(episode_id)
                            downloaded.add(episode_id)
                            print(f"Successfully processed and sent RSS episode: {episode_title}")
                finally:
                    cleanup_temp_files(raw_audio, chunks, chunks_folder)
        except Exception as e:
            print(f"[RSS error] {podcast_name}: {e}")

if __name__ == "__main__":
    process_rss_feeds()
