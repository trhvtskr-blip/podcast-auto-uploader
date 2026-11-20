import os
import re
import subprocess
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
import yt_dlp

# --- הגדרות ---
PODCASTS = [
    {
        "name": "HaKabranit",
        "playlist_url": "https://youtube.com/playlist?list=PLcv3NFnLaZVasCHfk6TUJ57_RM_BnlPHB&si=atO1B8vlmGIwfH93",
        "email": os.environ.get("TO_EMAIL"),
    }
]

BASE_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(BASE_DIR, "downloaded_youtube.txt")
CHUNK_DURATION = 255
MAX_PARTS_PER_ZIP = 5

def sanitize_filename(name):
    if not name:
        name = "episode"
    name = re.sub(r'[\\/*?:"<>|]', "", str(name))
    name = name.strip()
    return name[:150] if name else "episode"

def load_downloaded():
    if not os.path.exists(DOWNLOADED_FILE):
        return set()
    with open(DOWNLOADED_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())

def save_downloaded(url):
    os.makedirs(BASE_DIR, exist_ok=True)
    with open(DOWNLOADED_FILE, "a", encoding="utf-8") as f:
        f.write(url + "\n")

def split_audio(input_file, output_prefix, chunk_duration=CHUNK_DURATION):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", input_file],
        capture_output=True, text=True
    )
    try:
        total = float(result.stdout.strip())
    except:
        total = 0
    if total <= chunk_duration:
        return [input_file]
    parts = []
    start = 0
    idx = 1
    while start < total:
        out = f"{output_prefix}_part{idx}.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(start), "-t", str(chunk_duration),
             "-i", input_file, "-codec:a", "libmp3lame", "-q:a", "2", out],
            capture_output=True
        )
        if os.path.exists(out):
            parts.append(out)
        start += chunk_duration
        idx += 1
    return parts

def send_chunk_batch_as_zip(zip_path, podcast_name, episode_title, batch_num, total_batches):
    sender = os.environ.get("FROM_EMAIL")
    password = os.environ.get("EMAIL_PASSWORD")
    receiver = os.environ.get("TO_EMAIL")
    msg = MIMEMultipart()
    msg["From"] = sender
    msg["To"] = receiver
    msg["Subject"] = f"[{podcast_name}] {episode_title} - Part {batch_num}/{total_batches}"
    with open(zip_path, "rb") as f:
        part = MIMEBase("application", "zip")
        part.set_payload(f.read())
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{os.path.basename(zip_path)}"')
    msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(sender, password)
        server.send_message(msg)
    print(f"Sent batch {batch_num}/{total_batches} for {episode_title}")

def download_and_send_youtube(entry, podcast_name):
    video_id = entry.get("id", "")
    # בונה קישור מה-ID - תמיד עובד, גם אם webpage_url ריק
    video_url = entry.get("webpage_url") or entry.get("url")
    if not video_url or video_url == video_id:
        video_url = f"https://www.youtube.com/watch?v={video_id}"
    title = entry.get("title")
    if not title:
        title = f"HaKabranit - {video_id}"
    print(f"Found new YouTube episode: {title}")
    safe_title = sanitize_filename(title)
    os.makedirs(BASE_DIR, exist_ok=True)
    base_path = os.path.join(BASE_DIR, safe_title)
    output_template = base_path + ".%(ext)s"
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': output_template,
        'quiet': False,
        'no_warnings': False,
        'js_runtimes': {'node': {}, 'deno': {}},
        'extractor_args': {
            'youtube': {
                'player_client': ['android', 'ios'],
                'player_skip': ['webpage', 'configs'],
            }
        },
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([video_url])
    except Exception as e:
        print(f"[YouTube download failed] {title}: {e}")
        return False
    mp3_file = base_path + ".mp3"
    if not os.path.exists(mp3_file):
        print(f"MP3 not found for {title}")
        return False
    parts = split_audio(mp3_file, base_path)
    print(f"Split into {len(parts)} parts")
    batches = [parts[i:i + MAX_PARTS_PER_ZIP] for i in range(0, len(parts), MAX_PARTS_PER_ZIP)]
    for i, batch in enumerate(batches, start=1):
        zip_path = f"{base_path}_batch{i}.zip"
        subprocess.run(["zip", "-j", zip_path] + batch, capture_output=True)
        send_chunk_batch_as_zip(zip_path, podcast_name, title, i, len(batches))
        os.remove(zip_path)
    for p in parts:
        if os.path.exists(p) and p != mp3_file:
            os.remove(p)
    if os.path.exists(mp3_file):
        os.remove(mp3_file)
    save_downloaded(video_id if video_id else video_url)
    print(f"Successfully processed YouTube: {title}")
    return True

def process_podcast(podcast):
    print(f"--- Fetching YouTube playlist for: {podcast['name']} ---")
    downloaded = load_downloaded()
    # בלי extract_flat - ככה מקבלים גם את השם של הפרק
    ydl_opts_list = {
        'quiet': True,
        'skip_download': True,
        'extractor_args': {
            'youtube': {
                'player_client': ['android', 'ios'],
            }
        },
    }
    with yt_dlp.YoutubeDL(ydl_opts_list) as ydl:
        info = ydl.extract_info(podcast["playlist_url"], download=False)
    entries = info.get("entries", []) if info else []
    print(f"Found {len(entries)} videos in playlist")
    for entry in reversed(entries):
        if not entry:
            continue
        vid = entry.get("id", "")
        if vid in downloaded:
            continue
        success = download_and_send_youtube(entry, podcast["name"])
        if success:
            break
        else:
            break

if __name__ == "__main__":
    for p in PODCASTS:
        try:
            process_podcast(p)
        except Exception as e:
            print(f"Error in {p['name']}: {e}")
