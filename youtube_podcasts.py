import os
import re
import json
import smtplib
import subprocess
import traceback
import urllib.request
import urllib.error
import zipfile
from email.message import EmailMessage
import yt_dlp

# --- הגדרות ---
PODCASTS = [
    {
        "name": "AmitSegal",
        "channel_url": (
            "https://youtube.com/@amitsegalnews?si=L577Jv-q7JYjYbsu"
        ),
        "email": os.environ.get("TO_EMAIL") or os.environ.get("EMAIL_TO"),
    },
    {
        "name": "LeuManut",
        "channel_url": "https://youtube.com/@leumanut?si=7wsFI77gt4tKberU",
        "email": os.environ.get("TO_EMAIL") or os.environ.get("EMAIL_TO"),
    },
    {
        "name": "עודד הרוש",
        "id_prefix": "OdedHaroush",
        "playlist_url": (
            "https://youtube.com/playlist?list=PLTZug04_T3wP0q3oCTU8FmRvXAEgzQMq_&si=W8M_Pk2Kqdy6oAoa"
        ),
        "email": os.environ.get("TO_EMAIL") or os.environ.get("EMAIL_TO"),
    },
    {
        "name": "הקברניט",
        "id_prefix": "NewPlaylist",
        "playlist_url": (
            "https://youtube.com/playlist?list=PLcv3NFnLaZVasCHfk6TUJ57_RM_BnlPHB&si=Go0LfW010CBn0-1y"
        ),
        "reverse_playlist": False,
        "email": os.environ.get("TO_EMAIL") or os.environ.get("EMAIL_TO"),
    },
]

BASE_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(BASE_DIR, "downloaded_youtube.txt")

# 4:15 דקות = 255 שניות, עם חפיפה של 1 שנייה בין חלק לחלק
CHUNK_SECONDS = 255
OVERLAP_SECONDS = 1
FILES_PER_GROUP = 5
AUDIO_BITRATE = "128k"
MAX_LATEST_EPISODES = 2
MAX_FALLBACK_SCAN = 10

PIPED_INSTANCES = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi-libre.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://pipedapi.leptons.xyz",
]

def log(msg: str) -> None:
  print(msg, flush=True)

def sanitize_filename(name: str) -> str:
  if not name:
    return "episode"
  cleaned = re.sub(r'[\\/*?:"<>|]', "_", str(name))
  cleaned = re.sub(r"\s+", " ", cleaned).strip()
  return cleaned[:120] or "episode"

def load_downloaded(path: str = DOWNLOADED_FILE) -> set[str]:
  os.makedirs(BASE_DIR, exist_ok=True)
  if not os.path.exists(path):
    return set()
  with open(path, "r", encoding="utf-8") as f:
    return {line.strip() for line in f if line.strip()}

def save_downloaded(entry_id: str, path: str = DOWNLOADED_FILE) -> None:
  os.makedirs(BASE_DIR, exist_ok=True)
  with open(path, "a", encoding="utf-8") as f:
    f.write(f"{entry_id}\n")

def maybe_write_cookies_file() -> str | None:
  cookies_text = os.environ.get("YOUTUBE_COOKIES") or ""
  cookies_text = cookies_text.strip()
  if not cookies_text:
    return None
  # אם הסוד הוא קובץ עוגיות מלא, שמור אותו
  if "youtube.com" not in cookies_text and "HTTP" not in cookies_text:
    return None
  path = os.path.join(BASE_DIR, "cookies.txt")
  os.makedirs(BASE_DIR, exist_ok=True)
  with open(path, "w", encoding="utf-8") as f:
    f.write(cookies_text)
  log("Using cookies file from YOUTUBE_COOKIES")
  return path

def get_base_ydl_opts(quiet: bool = True, skip_download: bool = False, player_client: str = "android") -> dict:
  opts = {
      "quiet": quiet,
      "verbose": False,
      "no_warnings": quiet,
      "skip_download": skip_download,
      "ignoreerrors": True,
      "http_headers": {
          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
          "Accept-Language": "en-US,en;q=0.9,he;q=0.8",
      },
      "extractor_args": {
          "youtube": {
              "player_client": [player_client],
              "player_skip": ["configs"],
          }
      },
  }
  cookie_path = maybe_write_cookies_file()
  if cookie_path:
    opts["cookiefile"] = cookie_path
  return opts

def normalize_source_url(url: str, is_channel: bool = False) -> str:
  clean_url = (url or "").strip()
  if not is_channel:
    return clean_url
  base_no_query = clean_url.split("?")[0].rstrip("/")
  if "/@" in base_no_query and not any(
      base_no_query.endswith(suffix)
      for suffix in ("/videos", "/streams", "/shorts", "/featured", "/playlists")
  ):
    return f"{base_no_query}/videos"
  return clean_url

def get_audio_duration(filepath: str) -> float:
  res = subprocess.run(
      [
          "ffprobe",
          "-v",
          "error",
          "-show_entries",
          "format=duration",
          "-of",
          "default=noprint_wrappers=1:nokey=1",
          filepath,
      ],
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
      encoding="utf-8",
      errors="replace",
  )
  if res.returncode != 0:
    return 0.0
  try:
    return float(res.stdout.strip())
  except ValueError:
    return 0.0

def split_audio_to_chunks(
    input_audio: str, work_dir: str, podcast_name: str, episode_title: str
) -> list[str]:
  os.makedirs(work_dir, exist_ok=True)
  duration = get_audio_duration(input_audio)
  if duration <= 0:
    return []

  log(f"Audio duration: {duration:.1f}s -> splitting into {CHUNK_SECONDS}s chunks")
  step = max(1, CHUNK_SECONDS - OVERLAP_SECONDS)
  chunks = []
  start = 0.0
  part_num = 1
  safe_pod = sanitize_filename(podcast_name)
  safe_ep = sanitize_filename(episode_title)

  while start < duration:
    out_mp3 = os.path.join(
        work_dir, f"{safe_pod} - {safe_ep} - part_{part_num:02d}.mp3"
    )
    res = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start:.2f}",
            "-t",
            f"{CHUNK_SECONDS:.2f}",
            "-i",
            input_audio,
            "-map_metadata",
            "-1",
            "-c:a",
            "libmp3lame",
            "-b:a",
            AUDIO_BITRATE,
            out_mp3,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    if (
        res.returncode == 0
        and os.path.exists(out_mp3)
        and os.path.getsize(out_mp3) > 0
    ):
      chunks.append(out_mp3)
    start += step
    part_num += 1

  log(f"Created {len(chunks)} MP3 chunks")
  return chunks

def create_grouped_zips(
    chunks: list[str], work_dir: str, podcast_name: str, episode_title: str
) -> list[str]:
  safe_pod = sanitize_filename(podcast_name)
  safe_ep = sanitize_filename(episode_title)
  groups = [
      chunks[i : i + FILES_PER_GROUP]
      for i in range(0, len(chunks), FILES_PER_GROUP)
  ]
  total_groups = len(groups)
  zip_paths = []

  for group_idx, group_files in enumerate(groups, start=1):
    group_folder = os.path.join(
        work_dir, f"{safe_pod} - {safe_ep} - group_{group_idx}_of_{total_groups}"
    )
    os.makedirs(group_folder, exist_ok=True)

    zip_path = os.path.join(
        work_dir,
        f"{safe_pod} - {safe_ep} - part_{group_idx}_of_{total_groups}.zip",
    )
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
      for src_file in group_files:
        arcname = os.path.join(
            os.path.basename(group_folder), os.path.basename(src_file)
        )
        zf.write(src_file, arcname=arcname)

    size_mb = os.path.getsize(zip_path) / (1024 * 1024)
    log(
        f"Created ZIP ({len(group_files)} files, {size_mb:.2f} MB):"
        f" {os.path.basename(zip_path)}"
    )
    zip_paths.append(zip_path)

  return zip_paths

def send_zip_email(
    podcast_name: str,
    episode_title: str,
    zip_path: str,
    group_idx: int,
    total_groups: int,
    custom_to: str | None = None,
) -> bool:
  sender = (
      os.environ.get("EMAIL_USER")
      or os.environ.get("FROM_EMAIL")
      or os.environ.get("EMAIL_ADDRESS")
  )
  password = os.environ.get("EMAIL_PASS") or os.environ.get("EMAIL_PASSWORD")
  receiver = (
      custom_to
      or os.environ.get("EMAIL_TO")
      or os.environ.get("TO_EMAIL")
      or sender
  )

  if not sender or not password or not receiver:
    log("Missing email credentials/recipient in environment variables.")
    return False

  size_mb = os.path.getsize(zip_path) / (1024 * 1024)
  msg = EmailMessage()
  msg["Subject"] = (
      f"[{podcast_name}] {episode_title} ({group_idx}/{total_groups})"
  )
  msg["From"] = sender
  msg["To"] = receiver
  msg.set_content(
      f"Podcast: {podcast_name}\n"
      f"Episode: {episode_title}\n"
      f"Group: {group_idx} of {total_groups}\n"
      f"Archive size: {size_mb:.2f} MB"
  )

  with open(zip_path, "rb") as f:
    msg.add_attachment(
        f.read(),
        maintype="application",
        subtype="zip",
        filename=os.path.basename(zip_path),
    )

  smtp_server = os.environ.get("SMTP_SERVER") or "smtp.gmail.com"
  smtp_port = int(os.environ.get("SMTP_PORT") or "587")

  try:
    with smtplib.SMTP(smtp_server, smtp_port, timeout=120) as server:
      server.starttls()
      server.login(sender, password)
      server.send_message(msg)
    log(f"Sent email ({group_idx}/{total_groups}) for {episode_title}")
    return True
  except Exception as e:
    log(f"Failed sending email ({group_idx}/{total_groups}): {e}")
    return False

def cleanup_work_dir(raw_audio: str, work_dir: str) -> None:
  if raw_audio and os.path.exists(raw_audio):
    try:
      os.remove(raw_audio)
    except OSError:
      pass
  if work_dir and os.path.exists(work_dir):
    for root_dir, dirs, files in os.walk(work_dir, topdown=False):
      for name in files:
        try:
          os.remove(os.path.join(root_dir, name))
        except OSError:
          pass
      for name in dirs:
        try:
          os.rmdir(os.path.join(root_dir, name))
        except OSError:
          pass
    try:
      os.rmdir(work_dir)
    except OSError:
      pass

def try_piped_download(video_id: str, base_path: str) -> str | None:
  for instance in PIPED_INSTANCES:
    try:
      api_url = f"{instance}/streams/{video_id}"
      log(f"Trying Piped: {instance} for {video_id}")
      req = urllib.request.Request(
          api_url,
          headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
      )
      with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
      audio_streams = data.get("audioStreams") or []
      if not audio_streams:
        log(f"Piped {instance}: no audio streams")
        continue
      audio_streams.sort(key=lambda x: x.get("bitrate", 0) or 0, reverse=True)
      audio_url = audio_streams[0].get("url")
      if not audio_url:
        continue
      log(f"Piped found audio bitrate {audio_streams[0].get('bitrate')} from {instance}")
      tmp_path = base_path + ".tmp_audio"
      req2 = urllib.request.Request(
          audio_url, headers={"User-Agent": "Mozilla/5.0"}
      )
      with urllib.request.urlopen(req2, timeout=120) as r2, open(tmp_path, "wb") as out:
        while True:
          chunk = r2.read(1024 * 256)
          if not chunk:
            break
          out.write(chunk)
      if not os.path.exists(tmp_path) or os.path.getsize(tmp_path) < 10000:
        continue
      mp3_file = base_path + ".mp3"
      res = subprocess.run(
          ["ffmpeg", "-y", "-i", tmp_path, "-c:a", "libmp3lame", "-b:a", "128k", mp3_file],
          stdout=subprocess.PIPE,
          stderr=subprocess.PIPE,
          encoding="utf-8",
          errors="replace",
      )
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

def download_youtube_audio(video_url: str, base_path: str) -> str | None:
  video_id = ""
  if "v=" in video_url:
    video_id = video_url.split("v=")[-1].split("&")[0].strip()
  output_template = base_path + ".%(ext)s"
  for client in ["tv", "ios", "android", "web"]:
    log(f"Trying download with client: {client} for {video_url}")
    ydl_opts = get_base_ydl_opts(quiet=False, skip_download=False, player_client=client)
    ydl_opts.update({
        "outtmpl": output_template,
        "format": "bestaudio/best",
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "128",
        }],
    })
    try:
      with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([video_url])
    except Exception as e:
      log(f"[YouTube download failed with {client}] {video_url}: {e}")
    mp3_file = base_path + ".mp3"
    if os.path.exists(mp3_file) and os.path.getsize(mp3_file) > 0:
      log(f"MP3 ready with {client}: {os.path.basename(mp3_file)}")
      return mp3_file
    for ext in [".mp3", ".webm", ".m4a", ".mp4"]:
      tmp = base_path + ext
      if os.path.exists(tmp):
        try:
          os.remove(tmp)
        except OSError:
          pass
  # אם כל הלקוחות של יוטיוב נחסמו, מנסה דרך שרת Piped
  if video_id:
    log(f"All yt-dlp clients blocked, trying Piped fallback for {video_id}")
    piped_result = try_piped_download(video_id, base_path)
    if piped_result:
      return piped_result
  return None

def is_usable_entry(entry: dict) -> bool:
  if not isinstance(entry, dict):
    return False
  vid = str(entry.get("id") or "").strip()
  if not vid:
    return False
  title = str(entry.get("title") or "").strip().lower()
  if title in {"[private video]", "[deleted video]"}:
    return False
  return True

def download_and_send_youtube(
    entry: dict, podcast_name: str, custom_to: str | None = None
) -> bool:
  video_id = entry.get("id", "")
  video_url = entry.get("webpage_url") or entry.get("url")
  if (
      not video_url
      or video_url == video_id
      or not str(video_url).startswith("http")
  ):
    video_url = f"https://www.youtube.com/watch?v={video_id}"

  title = entry.get("title") or f"{podcast_name} - {video_id}"
  log(f"Downloading episode: {title} ({video_url})")

  safe_pod = sanitize_filename(podcast_name)
  safe_title = sanitize_filename(title)
  os.makedirs(BASE_DIR, exist_ok=True)
  base_path = os.path.join(BASE_DIR, f"{safe_pod} - {safe_title}")
  work_dir = os.path.join(BASE_DIR, f"work_yt_{safe_title[:40]}")
  raw_audio = None

  try:
    raw_audio = download_youtube_audio(video_url, base_path)
    if not raw_audio:
      log(f"MP3 not created for {title}")
      return False

    chunks = split_audio_to_chunks(raw_audio, work_dir, podcast_name, title)
    if not chunks:
      log(f"No chunks created for {title}")
      return False

    zip_paths = create_grouped_zips(chunks, work_dir, podcast_name, title)
    all_sent = True
    total_zips = len(zip_paths)

    for idx, zp in enumerate(zip_paths, start=1):
      if not send_zip_email(
          podcast_name, title, zp, idx, total_zips, custom_to=custom_to
      ):
        all_sent = False

    if all_sent:
      log(f"Successfully sent all ZIP batches for YouTube: {title}")
      return True
    return False
  finally:
    cleanup_work_dir(raw_audio, work_dir)

def try_entry(
    entry: dict,
    pod_name: str,
    id_prefix: str,
    downloaded: set[str],
    custom_to: str | None,
) -> str:
  vid = entry.get("id", "")
  url = entry.get("webpage_url") or entry.get("url") or vid
  eid = f"yt:{id_prefix}:{vid or url}"
  ep_label = entry.get("title") or vid

  if eid in downloaded or vid in downloaded or url in downloaded:
    log(f"Already downloaded & sent, skipping: {ep_label}")
    return "skipped"

  if download_and_send_youtube(entry, pod_name, custom_to=custom_to):
    save_downloaded(eid)
    downloaded.add(eid)
    return "sent"

  return "failed"

def process_podcast(podcast: dict, downloaded: set[str]) -> None:
  pod_name = podcast["name"]
  id_prefix = podcast.get("id_prefix") or pod_name
  is_channel = bool(podcast.get("channel_url"))
  raw_url = podcast.get("channel_url") or podcast.get("playlist_url") or ""
  source_url = normalize_source_url(raw_url, is_channel=is_channel)
  source_type = "channel" if is_channel else "playlist"

  log(f"--- Fetching YouTube {source_type} for: {pod_name} ({source_url}) ---")

  ydl_opts_list = get_base_ydl_opts(quiet=True, skip_download=True, player_client="android")
  ydl_opts_list["extract_flat"] = "in_playlist"

  with yt_dlp.YoutubeDL(ydl_opts_list) as ydl:
    info = ydl.extract_info(source_url, download=False)

  raw_entries = (info or {}).get("entries") or []
  usable_entries = [e for e in raw_entries if is_usable_entry(e)]
  log(
      f"Found {len(usable_entries)} usable videos out of {len(raw_entries)}"
      " items"
  )

  should_reverse = not is_channel and podcast.get("reverse_playlist", True)
  ordered_entries = (
      list(reversed(usable_entries)) if should_reverse else usable_entries
  )
  primary_entries = ordered_entries[:MAX_LATEST_EPISODES]
  log(f"Checking up to {len(primary_entries)} latest usable episodes")

  had_failure = False
  for entry in primary_entries:
    status = try_entry(
        entry, pod_name, id_prefix, downloaded, podcast.get("email")
    )
    if status == "failed":
      had_failure = True

  if had_failure and len(ordered_entries) > MAX_LATEST_EPISODES:
    fallback_entries = ordered_entries[MAX_LATEST_EPISODES:MAX_FALLBACK_SCAN]
    log(
        f"Latest episode(s) unavailable; scanning up to {len(fallback_entries)}"
        " earlier episodes"
    )
    for entry in fallback_entries:
      try_entry(entry, pod_name, id_prefix, downloaded, podcast.get("email"))

if __name__ == "__main__":
  os.makedirs(BASE_DIR, exist_ok=True)
  downloaded_history = load_downloaded()
  for p in PODCASTS:
    try:
      process_podcast(p, downloaded_history)
    except Exception as e:
      log(f"Error in {p['name']}: {e}")
      log(traceback.format_exc())
