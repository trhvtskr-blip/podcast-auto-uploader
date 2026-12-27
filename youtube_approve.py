# ===== אישור הורדת יוטיוב מהקו (שלוחה 4/5) =====
# חיים לוחץ 4 ואז 5 בקו, השרת מפעיל את הריצה הזו.
# קובץ youtube_pending.txt: שורה לכל סרטון ממתין, בפורמט: קישור | כותרת
# מנסים להוריד אודיו מיוטיוב כאן בגיטהב (יוטיוב חוסם לפעמים את גיטהב).
# הצלחה: ZIP רצועות 4:15 עם חפיפת שנייה לדרייב "העלאות מיוטיוב",
# אודיו עם תקליט כותרת לשלוחה 3 (קובץ בשם זמן, חדש ראשון), עדכון בשלוחה 7.
# כישלון הורדה: כותבים youtube_approved.txt, ומויישה מוריד בבדיקה הבאה שלו.

import json
import os
import re
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

import yemot_upload

PENDING_FILE = Path("youtube_pending.txt")
APPROVED_FILE = Path("youtube_approved.txt")
DRIVE_FOLDER = "העלאות מיוטיוב"
IL = timezone(timedelta(hours=2))


def log(msg):
    print(f"[יוטיוב-אישור] {msg}", flush=True)


def read_pending():
    items = []
    if PENDING_FILE.exists():
        for line in PENDING_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|", 1)]
            items.append({"url": parts[0], "title": parts[1] if len(parts) > 1 else ""})
    return items


def download_audio(url):
    """מנסה כמה לקוחות יוטיוב; מחזיר נתיב MP3 או None אם יוטיוב חסם."""
    for client in ("tv", "android", "web"):
        out = Path(tempfile.mkdtemp(prefix="yt_")) / "audio.%(ext)s"
        cmd = ["yt-dlp", "--no-playlist",
               "--extractor-args", f"youtube:player_client={client}",
               "-x", "--audio-format", "mp3", "-o", str(out), url]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        mp3 = out.with_suffix(".mp3")
        if r.returncode == 0 and mp3.exists() and mp3.stat().st_size > 0:
            log(f"ירד עם לקוח {client}")
            return mp3
        log(f"לקוח {client} נכשל: {r.stderr.strip()[-300:]}")
    return None


def make_strips_zip(mp3, title):
    """רצועות 4:15, חפיפת שנייה, ~96k, ZIP אחד."""
    duration = yemot_upload._duration_seconds(mp3)
    safe = re.sub(r'[\\/:*?"<>|]', "", title).strip() or "סרטון מיוטיוב"
    tmpdir = Path(tempfile.mkdtemp(prefix="strips_"))
    strip_len, step = 255, 254
    count = max(1, int((duration - 1) // step) + 1) if duration else 1
    names = []
    for i in range(count):
        name = f"{safe} - חלק {i + 1:02d}.mp3"
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-ss", str(i * step), "-t", str(strip_len), "-i", str(mp3),
             "-ac", "1", "-c:a", "libmp3lame", "-b:a", "96k", str(tmpdir / name)],
            check=True, timeout=900)
        names.append(name)
    zip_path = tmpdir / f"{safe} - רצועות.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.write(tmpdir / name, name)
    return zip_path


def drive_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def upload_drive(file_path, token):
    q = f"name='{DRIVE_FOLDER}' and mimeType='application/vnd.google-apps.folder' and 'root' in parents and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files",
                     headers={"Authorization": f"Bearer {token}"},
                     params={"q": q, "fields": "files(id)"}, timeout=30)
    files = r.json().get("files", [])
    if files:
        folder_id = files[0]["id"]
    else:
        r = requests.post("https://www.googleapis.com/drive/v3/files",
                          headers={"Authorization": f"Bearer {token}"},
                          json={"name": DRIVE_FOLDER,
                                "mimeType": "application/vnd.google-apps.folder",
                                "parents": ["root"]}, timeout=30)
        r.raise_for_status()
        folder_id = r.json()["id"]
    metadata = {"name": Path(file_path).name, "parents": [folder_id]}
    with open(file_path, "rb") as fh:
        r = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
            headers={"Authorization": f"Bearer {token}"},
            files={"metadata": ("metadata", json.dumps(metadata), "application/json"),
                   "file": (Path(file_path).name, fh, "application/zip")},
            timeout=1800)
    r.raise_for_status()
    log(f"עלה לדרייב: {Path(file_path).name}")


def upload_line(mp3, title):
    """תקליט כותרת + אודיו בקובץ אחד בשם זמן, לשלוחה 3 (חדש ראשון)."""
    if not yemot_upload.enabled():
        log("אין סיסמת קו, מדלג על שלוחה 3")
        return
    compressed = yemot_upload._compress_64k(mp3)
    intro = yemot_upload._title_announcement(title, "יוטיוב")
    final = compressed
    if intro:
        fd, out = tempfile.mkstemp(suffix=".mp3", prefix="yt_line_")
        os.close(fd)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(intro), "-i", str(compressed),
             "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1",
             "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k", out],
            check=True, timeout=900)
        final = Path(out)
    stamp = datetime.now(IL).strftime("%Y%m%d%H%M%S")
    yemot_upload._upload_one(final, "3", stamp)
    yemot_upload.announce_update(f"ירד סרטון מיוטיוב: {title}. הוא בשלוחה שלוש ובדרייב.")


def main():
    items = read_pending()
    if not items:
        log("אין סרטונים ממתינים")
        return
    remaining = []
    for item in items:
        mp3 = download_audio(item["url"])
        if not mp3:
            remaining.append(item)
            continue
        title = item["title"] or "סרטון מיוטיוב"
        try:
            upload_drive(make_strips_zip(mp3, title), drive_token())
            upload_line(mp3, title)
            log(f"גמור: {title}")
        except Exception as e:
            log(f"נכשל אחרי הורדה ({title}): {e}")
            remaining.append(item)
    if remaining:
        # יוטיוב חסם את גיטהב: מסמנים אישור, מויישה יוריד בבדיקה הבאה
        APPROVED_FILE.write_text(
            datetime.now(IL).strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
        PENDING_FILE.write_text(
            "\n".join(f"{i['url']} | {i['title']}" for i in remaining) + "\n",
            encoding="utf-8")
        log("סומן אישור למויישה")
    else:
        PENDING_FILE.write_text("", encoding="utf-8")
        if APPROVED_FILE.exists():
            APPROVED_FILE.write_text("", encoding="utf-8")


if __name__ == "__main__":
    main()
