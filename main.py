import os
import re
import smtplib
import subprocess
import traceback
import xml.etree.ElementTree as ET
import zipfile
from email.message import EmailMessage
import feedparser
import requests

OUTPUT_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")

# 4:15 דקות = 255 שניות, עם חפיפה של 1 שנייה בין חלק לחלק
CHUNK_SECONDS = 255
OVERLAP_SECONDS = 1
FILES_PER_GROUP = 5
AUDIO_BITRATE = "128k"
MAX_LATEST_PER_FEED = 2

RSS_FEEDS = {
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "HaLiberal": "https://anchor.fm/s/1152a1cbc/podcast/rss",
    "Al_HaMashmaut": "https://feeds.buzzsprout.com/278171.rss",
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Ori_Melamed": "https://anchor.fm/s/f5b254a8/podcast/rss",
    "HaKarnaf": "https://feeds.megaphone.fm/POLTD2316968013",
    "Kampainla": "https://anchor.fm/s/10b844890/podcast/rss",
    "Limin_Shor": "https://anchor.fm/s/11846571c/podcast/rss",
    "Besalon_Shel_Sharon": "https://feed.podbean.com/sharongaloffice/feed.xml",
    "Hayda": "https://feeds.megaphone.fm/POLTD6860225458",
    "HaKoteret": "https://www.omnycontent.com/d/playlist/de0f04c1-f777-4661-b029-af6d01426cad/026b5414-4254-4038-9761-af7a00e8707e/30c4e768-7d14-4c98-bb13-af7a00e87095/podcast.rss",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8",
}


def clean_utf8_text(value) -> str:
  if value is None:
    return ""
  if isinstance(value, bytes):
    return value.decode("utf-8", errors="replace")
  return str(value).encode("utf-8", errors="replace").decode("utf-8")


def sanitize_filename(name: str) -> str:
  safe_text = clean_utf8_text(name)
  cleaned = re.sub(r'[\\/*?:"<>|]', "_", safe_text)
  cleaned = re.sub(r"\s+", " ", cleaned).strip()
  return cleaned[:100] or "episode"


def load_downloaded(path: str = DOWNLOADED_FILE) -> set[str]:
  os.makedirs(OUTPUT_DIR, exist_ok=True)
  if not os.path.exists(path):
    return set()
  with open(path, encoding="utf-8", errors="replace") as f:
    return {line.strip() for line in f if line.strip()}


def save_downloaded(entry_id: str, path: str = DOWNLOADED_FILE) -> None:
  os.makedirs(OUTPUT_DIR, exist_ok=True)
  safe_id = clean_utf8_text(entry_id)
  with open(path, "a", encoding="utf-8") as f:
    f.write(f"{safe_id}\n")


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
        folder_arcname = os.path.join(
            os.path.basename(group_folder), os.path.basename(src_file)
        )
        zf.write(src_file, arcname=folder_arcname)

    size_mb = os.path.getsize(zip_path) / (1024 * 1024)
    print(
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
) -> bool:
  user = os.environ.get("EMAIL_USER")
  pwd = os.environ.get("EMAIL_PASS")
  to_addr = os.environ.get("EMAIL_TO") or os.environ.get("TO_EMAIL") or user
  if not user or not pwd or not to_addr:
    print("Missing EMAIL_USER / EMAIL_PASS / EMAIL_TO")
    return False

  safe_pod = clean_utf8_text(podcast_name)
  safe_ep = clean_utf8_text(episode_title)
  size_mb = os.path.getsize(zip_path) / (1024 * 1024)
  msg = EmailMessage()
  msg["Subject"] = f"[{safe_pod}] {safe_ep} ({group_idx}/{total_groups})"
  msg["From"] = user
  msg["To"] = to_addr
  msg.set_content(
      f"Podcast: {safe_pod}\n"
      f"Episode: {safe_ep}\n"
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
      server.login(user, pwd)
      server.send_message(msg)
    print(f"Sent email ({group_idx}/{total_groups}) for {safe_ep}")
    return True
  except Exception as e:
    print(f"Failed sending email ({group_idx}/{total_groups}): {e}")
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


def parse_xml_fallback_items(raw_bytes: bytes, pod_name: str) -> list[dict]:
  text = raw_bytes.decode("utf-8", errors="replace")
  text = re.sub(
      r'<\?xml[^>]*encoding=["\'][^"\']*["\'][^>]*\?>',
      '<?xml version="1.0" encoding="utf-8"?>',
      text,
      count=1,
      flags=re.IGNORECASE,
  )
  items = []
  try:
    root = ET.fromstring(text)
    for item in root.findall(".//item")[:MAX_LATEST_PER_FEED]:
      title = clean_utf8_text(item.findtext("title")) or "Episode"
      guid = clean_utf8_text(item.findtext("guid"))
      link = clean_utf8_text(item.findtext("link"))
      enc = item.find("enclosure")
      audio_url = (
          clean_utf8_text(enc.attrib.get("url"))
          if enc is not None and enc.attrib
          else ""
      )
      ep_id = guid or link or title
      items.append({
          "id": ep_id,
          "title": title,
          "audio_url": audio_url,
      })
  except Exception as e:
    print(f"[{pod_name}] XML fallback parse error: {clean_utf8_text(e)}")
  return items


def extract_entries_safely(url: str, pod_name: str) -> list[dict]:
  raw_bytes = b""
  try:
    resp = requests.get(
        url, headers=HEADERS, timeout=30, allow_redirects=True
    )
    print(
        f"[{pod_name}] requests status={resp.status_code},"
        f" bytes={len(resp.content)}"
    )
    if resp.status_code == 200 and resp.content:
      raw_bytes = resp.content
  except Exception as e:
    print(f"[{pod_name}] requests error: {clean_utf8_text(e)}")

  parsed_entries = []
  if raw_bytes:
    try:
      clean_text = raw_bytes.decode("utf-8", errors="replace")
      clean_text = re.sub(
          r'<\?xml[^>]*encoding=["\'][^"\']*["\'][^>]*\?>',
          '<?xml version="1.0" encoding="utf-8"?>',
          clean_text,
          count=1,
          flags=re.IGNORECASE,
      )
      feed = feedparser.parse(clean_text.encode("utf-8", errors="replace"))
      for entry in (feed.entries or [])[:MAX_LATEST_PER_FEED]:
        try:
          ep_id = clean_utf8_text(
              entry.get("id") or entry.get("link") or entry.get("title")
          )
          title = clean_utf8_text(entry.get("title")) or "Episode"
          audio_url = ""
          for enc in entry.get("enclosures", []) or []:
            href = enc.get("href") or enc.get("url")
            if href:
              audio_url = clean_utf8_text(href)
              break
          if not audio_url:
            for link in entry.get("links", []) or []:
              if "audio" in clean_utf8_text(link.get("type")) and link.get(
                  "href"
              ):
                audio_url = clean_utf8_text(link.get("href"))
                break
          if ep_id:
            parsed_entries.append({
                "id": ep_id,
                "title": title,
                "audio_url": audio_url,
            })
        except Exception as item_err:
          print(
              f"[{pod_name}] feedparser item skipped:"
              f" {clean_utf8_text(item_err)}"
          )
    except Exception as fp_err:
      print(
          f"[{pod_name}] feedparser failed: {clean_utf8_text(fp_err)} -> trying"
          " XML fallback"
      )

  if not parsed_entries and raw_bytes:
    parsed_entries = parse_xml_fallback_items(raw_bytes, pod_name)

  return parsed_entries


def download_file(url: str, dest: str) -> bool:
  header_attempts = [
      {
          "User-Agent": (
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
              " (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
          ),
          "Accept": "audio/mpeg, audio/*, */*;q=0.8",
          "Accept-Language": "en-US,en;q=0.9,he;q=0.8",
          "Referer": "https://podcasts.apple.com/",
          "Connection": "keep-alive",
      },
      {
          "User-Agent": (
              "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
              " AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148"
              " Safari/604.1"
          ),
          "Accept": "*/*",
          "Referer": "https://feeds.buzzsprout.com/",
      },
  ]
  last_err = ""
  for headers in header_attempts:
    try:
      with requests.get(
          url, headers=headers, stream=True, timeout=180, allow_redirects=True
      ) as resp:
        if resp.status_code == 403:
          print("Got 403, trying next headers...")
          last_err = "403"
          continue
        resp.raise_for_status()
        with open(dest, "wb") as f:
          for chunk in resp.iter_content(chunk_size=8192):
            if chunk:
              f.write(chunk)
      if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return True
    except Exception as e:
      last_err = str(e)
      print(f"download try failed: {e}")

  try:
    res = subprocess.run(
        [
            "curl",
            "-L",
            "-A",
            "Mozilla/5.0",
            "--max-time",
            "180",
            "-o",
            dest,
            url,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
    )
    if (
        res.returncode == 0
        and os.path.exists(dest)
        and os.path.getsize(dest) > 0
    ):
      return True
  except Exception as e:
    print(f"curl fallback failed: {e}")

  print(f"All download attempts failed: {last_err}")
  return False


def process_rss_feeds() -> None:
  os.makedirs(OUTPUT_DIR, exist_ok=True)
  downloaded = load_downloaded()

  for pod, url in RSS_FEEDS.items():
    print(f"--- Fetching RSS for: {pod} ---")
    try:
      entries = extract_entries_safely(url, pod)
      if not entries:
        print(f"No entries for {pod}")
        continue

      for entry in entries[:MAX_LATEST_PER_FEED]:
        try:
          ep_id = clean_utf8_text(entry.get("id"))
          if not ep_id:
            continue
          eid = f"rss:{pod}:{ep_id}"
          title = clean_utf8_text(entry.get("title")) or "Episode"

          if eid in downloaded:
            print(f"Already downloaded & sent, skipping: {title}")
            continue

          audio_url = clean_utf8_text(entry.get("audio_url"))
          if not audio_url:
            print(f"No audio URL: {title}")
            continue

          print(f"New episode found, downloading: {title}")
          safe_pod = sanitize_filename(pod)
          safe_ep = sanitize_filename(title)
          raw_audio = os.path.join(OUTPUT_DIR, f"{safe_pod} - {safe_ep}.mp3")
          work_dir = os.path.join(OUTPUT_DIR, f"work_{safe_pod}_{safe_ep[:40]}")
          chunks = []

          try:
            if not download_file(audio_url, raw_audio):
              print(f"Download failed: {title}")
              continue

            chunks = split_audio_to_chunks(raw_audio, work_dir, pod, title)
            if not chunks:
              print(f"No chunks created for: {title}")
              continue

            zip_paths = create_grouped_zips(chunks, work_dir, pod, title)
            all_sent = True
            total_zips = len(zip_paths)

            for idx, zp in enumerate(zip_paths, start=1):
              if not send_zip_email(pod, title, zp, idx, total_zips):
                all_sent = False

            if all_sent:
              save_downloaded(eid)
              downloaded.add(eid)
              print(f"Successfully processed and sent: {title}")
          finally:
            cleanup_work_dir(raw_audio, work_dir)
        except Exception as entry_err:
          print(f"[Entry error] {pod}: {clean_utf8_text(entry_err)}")
          print(clean_utf8_text(traceback.format_exc()))

    except Exception as e:
      print(f"[RSS error] {pod}: {clean_utf8_text(e)}")


if __name__ == "__main__":
  process_rss_feeds()
