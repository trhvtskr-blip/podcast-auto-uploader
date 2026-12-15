import os
import re
import json
import subprocess
import urllib.request
import feedparser
from datetime import datetime
from zoneinfo import ZoneInfo
from convertdate import hebrew
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CHANNELS = [
    {"name": "עמית סגל", "type": "handle", "handle": "amitsegalnews"},
    {"name": "לאומנות", "type": "channel_id", "channel_id": "UCHIFpmAnJMX57gU2X1usZ_A"},
    {"name": "עודד הרוש", "type": "playlist", "playlist_id": "PLTZug04_T3wP0q3oCTU8FmRvXAEgzQMq_"},
    {"name": "הקברניט", "type": "playlist", "playlist_id": "PLcv3NFnLaZVasCHfk6TUJ57_RM_BnlPHB"},
]

HISTORY_FILE = "youtube_history.txt"

PIPED_INSTANCES = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi-libre.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://pipedapi.leptons.xyz",
]

def log(msg):
    print(msg, flush=True)

def sanitize_filename(name):
    if not name:
        return "episode"
    cleaned = re.sub(r'[\\/*?:"<>|]', "_", str(name))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:120] or "episode"

def load_history():
    if not os.path.exists(HISTORY_FILE):
        return set()
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}

def save_history(entry):
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(f"{entry}\n")

def get_channel_id_from_handle(handle):
    try:
        url = f"https://www.youtube.com/@{handle}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m = re.search(r'"channelId":"(UC[^"]+)"', html)
        if m:
            return m.group(1)
        m2 = re.search(r'"browseId":"(UC[^"]+)"', html)
        if m2:
            return m2.group(1)
    except Exception as e:
        log(f"Could not resolve handle {handle}: {e}")
    return None

def get_feed_url(ch):
    if ch["type"] == "channel_id":
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={ch['channel_id']}"
    if ch["type"] == "playlist":
        return f"https://www.youtube.com/feeds/videos.xml?playlist_id={ch['playlist_id']}"
    if ch["type"] == "handle":
        cid = get_channel_id_from_handle(ch["handle"])
        if cid:
            log(f"Resolved {ch['handle']} to {cid}")
            return f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        return None
    return None

def get_latest_videos(ch):
    feed_url = get_feed_url(ch)
    if not feed_url:
        log(f"No feed URL for {ch['name']}")
        return []
    log(f"Fetching RSS for {ch['name']}: {feed_url}")
    feed = feedparser.parse(feed_url)
    videos = []
    for e in feed.entries[:2]:
        vid = ""
        if "yt_videoid" in e:
            vid = e.yt_videoid
        elif "id" in e and "yt:video:" in e.id:
            vid = e.id.split("yt:video:")[-1]
        elif "link" in e and "v=" in e.link:
            vid = e.link.split("v=")[-1].split("&")[0]
        if not vid:
            continue
        videos.append({"id": vid, "title": e.get("title", vid), "url": f"https://www.youtube.com/watch?v={vid}"})
    log(f"Found {len(videos)} latest for {ch['name']}")
    return videos
def try_piped_download(video_id, base_path):
    for instance in PIPED_INSTANCES:
        try:
            api_url = f"{instance}/streams/{video_id}"
            log(f"Trying Piped {instance} for {video_id}")
            req = urllib.request.Request(api_url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            audio_streams = data.get("audioStreams") or []
            if not audio_streams:
                continue
            audio_streams.sort(key=lambda x: x.get("bitrate", 0) or 0, reverse=True)
            audio_url = audio_streams[0].get("url")
            if not audio_url:
                continue
            tmp_path = base_path + ".tmp_audio"
            req2 = urllib.request.Request(audio_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req2, timeout=120) as r2, open(tmp_path, "wb") as out:
                while True:
                    chunk = r2.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
            if not os.path.exists(tmp_path) or os.path.getsize(tmp_path) < 10000:
                continue
            mp3_file = base_path + ".mp3"
            res = subprocess.run(["ffmpeg", "-y", "-i", tmp_path, "-c:a", "libmp3lame", "-b:a", "128k", mp3_file], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            if res.returncode == 0 and os.path.exists(mp3_file) and os.path.getsize(mp3_file) > 0:
                log(f"MP3 ready via Piped {instance}")
                return mp3_file
        except Exception as e:
            log(f"Piped {instance} failed: {e}")
            continue
    return None

def try_ytdlp_download(video_url, base_path):
    try:
        import yt_dlp
    except Exception as e:
        log(f"yt-dlp not available: {e}")
        return None
    for client in ["web", "tv", "ios", "android"]:
        log(f"Trying yt-dlp client {client} for {video_url}")
        opts = {
            "quiet": True,
            "no_warnings": True,
            "ignoreerrors": True,
            "outtmpl": base_path + ".%(ext)s",
            "format": "bestaudio/best",
            "extractor_args": {"youtube": {"player_client": [client], "player_skip": ["configs"]}},
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}],
        }
        cookies = os.environ.get("YOUTUBE_COOKIES", "").strip()
        if cookies and "youtube.com" in cookies:
            cpath = "cookies_tmp.txt"
            with open(cpath, "w", encoding="utf-8") as f:
                f.write(cookies)
            opts["cookiefile"] = cpath
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([video_url])
        except Exception as e:
            log(f"yt-dlp {client} failed: {e}")
        mp3_file = base_path + ".mp3"
        if os.path.exists(mp3_file) and os.path.getsize(mp3_file) > 0:
            return mp3_file
    return None

def download_audio(video_id, video_url, base_path):
    r = try_piped_download(video_id, base_path)
    if r:
        return r
    log("Piped failed, trying yt-dlp fallback")
    return try_ytdlp_download(video_url, base_path)

def get_drive_service():
    creds = Credentials(None, refresh_token=os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"], client_id=os.environ["GOOGLE_OAUTH_CLIENT_ID"], client_secret=os.environ["GOOGLE_OAUTH_CLIENT_SECRET"], token_uri="https://oauth2.googleapis.com/token")
    return build("drive", "v3", credentials=creds)

def get_hebrew_str():
    now = datetime.now(ZoneInfo("Asia/Jerusalem"))
    hy, hm, hd = hebrew.from_gregorian(now.year, now.month, now.day)
    if hebrew.leap(hy):
        months = ["", "תשרי", "חשוון", "כסלו", "טבת", "שבט", "אדר א", "אדר ב", "ניסן", "אייר", "סיון", "תמוז", "אב", "אלול"]
    else:
        months = ["", "תשרי", "חשוון", "כסלו", "טבת", "שבט", "אדר", "ניסן", "אייר", "סיון", "תמוז", "אב", "אלול"]
    return now, f"{hd} ב{months[hm]}"

def upload_to_drive(service, local_path, channel_name, title, now, hebrew_str):
    folder_name = f"יוטיוב - {channel_name} - {hebrew_str} - {now.strftime('%d.%m.%Y')}"
    folder = service.files().create(body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [os.environ["DRIVE_FOLDER_ID"]]}, fields="id").execute()
    folder_id = folder.get("id")
    file_name = f"{sanitize_filename(channel_name)} - {sanitize_filename(title)}.mp3"
    media = MediaFileUpload(local_path, mimetype="audio/mpeg", resumable=True)
    service.files().create(body={"name": file_name, "parents": [folder_id]}, media_body=media, fields="id").execute()
    log(f"Uploaded {file_name} to {folder_name}")

def process_channel(ch, service, history, now, hebrew_str):
    videos = get_latest_videos(ch)
    for v in videos:
        eid = f"yt:{ch['name']}:{v['id']}"
        if eid in history:
            log(f"Already uploaded, skipping: {v['title']}")
            continue
        log(f"Downloading: {v['title']}")
        base = f"dl_{sanitize_filename(ch['name'])}_{v['id']}"
        mp3 = download_audio(v["id"], v["url"], base)
        if not mp3:
            log(f"Failed to download {v['title']}")
            continue
        try:
            upload_to_drive(service, mp3, ch["name"], v["title"], now, hebrew_str)
            save_history(eid)
            history.add(eid)
        except Exception as e:
            log(f"Upload failed for {v['title']}: {e}")
        finally:
            try:
                if os.path.exists(mp3):
                    os.remove(mp3)
            except OSError:
                pass

if __name__ == "__main__":
    history = load_history()
    service = get_drive_service()
    now, hebrew_str = get_hebrew_str()
    for ch in CHANNELS:
        try:
            process_channel(ch, service, history, now, hebrew_str)
        except Exception as e:
            log(f"Error in {ch['name']}: {e}")
