import os
import re
import zipfile
import smtplib
import subprocess
import json
from email.message import EmailMessage

OUTPUT_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(OUTPUT_DIR, "downloaded_youtube.txt")
CHUNK_SECONDS = 255
OVERLAP_SECONDS = 1
BATCH_SIZE = 5

# כאן תמלא בעתיד את ערוצי היוטיוב שלך, ככה:
# "HaKvarnit": "https://youtube.com/playlist?list=PLxxxx"
# כרגע ריק - אז הוא פשוט ידלג ולא יעשה כלום, ולא ישבש את ה-RSS
YOUTUBE_FEEDS = {}

def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:100] or "episode"

def load_downloaded(path=DOWNLOADED_FILE) -> set:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}

def save_downloaded(episode_id: str, path=DOWNLOADED_FILE) -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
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
