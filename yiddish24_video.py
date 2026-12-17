#!/usr/bin/env python3
"""הפעלה ידנית: מוריד את הסרטון האחרון של 'דער ירושלימער' מ-yiddish24,
מכווץ לגודל יעד, חותך לרצועות זמן, מטמיע כל רצועה בקובץ HTML ומעלה ל-Drive.
מופעל רק ידנית מהכפתור ב-Actions (workflow_dispatch), בלי תזמון."""
import base64
import html as html_mod
import json
import os
import re
import subprocess
import zipfile
import sys
from pathlib import Path

import requests

SERIES_ID = 270
SERIES_URL = f"https://www.yiddish24.com/video/{SERIES_ID}"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "he,en;q=0.8"}
SESSION = requests.Session()
SESSION.headers.update(UA)
TARGET_MB = float(os.getenv("TARGET_MB", "250") or 250)
STRIP_MINUTES = float(os.getenv("STRIP_MINUTES", "4") or 4)
EPISODES = max(1, int(float(os.getenv("EPISODES", "2") or 2)))
WORK = Path("yiddish24_work")
HISTORY_FILE = Path("yiddish24_history.txt")


def log(msg):
    print(msg, flush=True)


# ---------- Drive (אותה דרך כמו jewishstatus.py) ----------
def get_access_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def find_folder(name, parent_id, token):
    safe = name.replace("'", "\\'")
    q = f"name='{safe}' and mimeType='application/vnd.google-apps.folder' and '{parent_id}' in parents and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files",
                     headers={"Authorization": f"Bearer {token}"},
                     params={"q": q, "fields": "files(id,name)"}, timeout=30)
    files = r.json().get("files", [])
    return files[0]["id"] if files else None


def create_folder(name, parent_id, token):
    r = requests.post("https://www.googleapis.com/drive/v3/files",
                      headers={"Authorization": f"Bearer {token}"},
                      json={"name": name, "mimeType": "application/vnd.google-apps.folder",
                            "parents": [parent_id]}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]


def get_or_create_folder(name, parent_id, token):
    return find_folder(name, parent_id, token) or create_folder(name, parent_id, token)


def folder_exists_anywhere(name, token):
    """בודק אם תיקיית הפרק כבר קיימת בדרייב (מכל יום), כדי לא להעלות כפול."""
    safe = name.replace("'", "\\'")
    q = f"name='{safe}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files",
                     headers={"Authorization": f"Bearer {token}"},
                     params={"q": q, "fields": "files(id,name)"}, timeout=30)
    return bool(r.json().get("files"))


def get_daily_subfolder(token, sub_name):
    from datetime import datetime, timedelta
    root = os.getenv("DRIVE_FOLDER_ID", "").strip()
    today = (datetime.utcnow() + timedelta(hours=2)).strftime("%d-%m-%Y")
    daily_id = get_or_create_folder(today, root, token)
    return get_or_create_folder(sub_name, daily_id, token)


def upload_to_drive(file_path: Path, token: str, folder_id: str):
    metadata = {"name": file_path.name, "parents": [folder_id]}
    headers = {"Authorization": f"Bearer {token}"}
    size = file_path.stat().st_size
    if size <= 5 * 1024 * 1024:
        with open(file_path, "rb") as fh:
            files = {"metadata": ("metadata", json.dumps(metadata), "application/json"),
                     "file": (file_path.name, fh, "application/octet-stream")}
            r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
                              headers=headers, files=files, timeout=600)
        r.raise_for_status()
    else:
        init = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable",
                             headers={**headers, "Content-Type": "application/json; charset=UTF-8",
                                      "X-Upload-Content-Type": "application/octet-stream",
                                      "X-Upload-Content-Length": str(size)},
                             json=metadata, timeout=60)
        init.raise_for_status()
        session_url = init.headers["Location"]
        chunk_size = 8 * 1024 * 1024
        offset = 0
        with open(file_path, "rb") as fh:
            while offset < size:
                chunk = fh.read(chunk_size)
                end = offset + len(chunk) - 1
                r = requests.put(session_url, data=chunk,
                                 headers={"Content-Length": str(len(chunk)),
                                          "Content-Range": f"bytes {offset}-{end}/{size}"},
                                 timeout=600)
                if r.status_code in (200, 201):
                    break
                if r.status_code != 308:
                    r.raise_for_status()
                offset = end + 1
    log(f"הועלה לדרייב: {file_path.name} ({round(size/1024/1024, 2)} MB)")


# ---------- איתור הסרטון האחרון ----------
def strip_tags(fragment):
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    return re.sub(r"\s+", " ", html_mod.unescape(text)).strip()


def find_latest(count=2):
    r = SESSION.get(SERIES_URL, timeout=60)
    r.raise_for_status()
    page = r.text
    # קישורי פריטים בסדר הופעתם בדף הסדרה: הראשון הוא החדש ביותר
    seen = []
    for m in re.finditer(rf"/video/items/{SERIES_ID}/(\d+)", page):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    if not seen:
        raise SystemExit("לא נמצאו סרטונים בדף הסדרה")
    log(f"פריטים בדף הסדרה (מהחדש): {seen[:5]}")
    # תמונה ממוזערת לכל פריט: שם הקובץ שלה זהה לשם קובץ הווידאו, רק סיומת שונה
    thumbs = {}
    for u in re.findall(r"https?://[^\s\"'<>]+-(\d+)\.jpg", page):
        pass
    for m in re.finditer(r"(https?://[^\s\"'<>]+-(\d+))\.jpg", page):
        thumbs.setdefault(m.group(2), m.group(1))
    result = []
    for item_id in seen[:count]:
        title = ""
        m = re.search(rf'<a[^>]+href="[^"]*/video/items/{SERIES_ID}/{item_id}"[^>]*>(.*?)</a>',
                      page, re.S)
        if m:
            alt = re.search(r'alt="([^"]+)"', m.group(1))
            if alt:
                title = strip_tags(alt.group(1))
            if not title:
                text = strip_tags(m.group(1))
                title = text.split("דער ירושלימער")[0].strip()
        result.append((item_id, title, thumbs.get(item_id, "")))
    return result


def find_video_url(item_id, thumb_base=""):
    url = f"https://www.yiddish24.com/video/items/{SERIES_ID}/{item_id}"
    r = SESSION.get(url, timeout=60)
    r.raise_for_status()
    page = r.text.replace("\\/", "/").replace("&amp;", "&")
    title = ""
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    if m:
        title = strip_tags(m.group(1)).split("|")[0].strip()
    mp4s = []
    for u in re.findall(r"https?://[^\s\"'<>]+\.mp4(?:\?[^\s\"'<>]*)?", page):
        if u not in mp4s:
            mp4s.append(u)
    log(f"כתובות mp4 בדף הפריט: {mp4s[:5]}")
    # בדף הפריט מופיעים סרטונים קשורים; רק קובץ שמסתיים במזהה הפריט הוא הפרק עצמו
    mine = [u for u in mp4s if re.search(rf"-{item_id}\.mp4(\?|$)", u)]
    if mine:
        return mine[0], title
    if thumb_base:
        # שם התמונה הממוזערת מדף הסדרה = שם קובץ הווידאו
        return thumb_base + ".mp4", title
    # גיבוי: תמונה ממוזערת עם אותו שם בסיס כמו קובץ הווידאו
    jpgs = []
    for u in re.findall(r"https?://[^\s\"'<>]+\.jpg(?:\?[^\s\"'<>]*)?", page):
        if "yiddish24" in u and u not in jpgs:
            jpgs.append(u)
    log(f"לא נמצא mp4 בדף; מנסה לגזור מתמונות: {jpgs[:5]}")
    for jpg in jpgs:
        candidate = re.sub(r"\.jpg(\?.*)?$", ".mp4", jpg)
        try:
            head = SESSION.head(candidate, timeout=30, allow_redirects=True)
            ctype = head.headers.get("Content-Type", "")
            length = int(head.headers.get("Content-Length") or 0)
            log(f"בדיקת {candidate}: {head.status_code} {ctype} {length} bytes")
            if head.status_code == 200 and length > 1_000_000:
                return candidate, title
        except Exception as e:
            log(f"בדיקת {candidate} נכשלה: {e}")
    raise SystemExit("לא נמצאה כתובת וידאו בדף הפריט")


def download(url, dest: Path, referer=""):
    log(f"מוריד: {url}")
    done = 0
    next_log = 50 * 1024 * 1024
    headers = {"Referer": referer or "https://www.yiddish24.com/", "Accept": "*/*"}
    with SESSION.get(url, headers=headers, stream=True, timeout=120) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                fh.write(chunk)
                done += len(chunk)
                if done >= next_log:
                    log(f"ירדו {done//1024//1024} MB" + (f" מתוך {total//1024//1024}" if total else ""))
                    next_log += 50 * 1024 * 1024
    log(f"הורדה הושלמה: {round(dest.stat().st_size/1024/1024, 1)} MB")


def probe(path: Path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-show_entries", "stream=codec_type,height", "-of", "json", str(path)], text=True)
    data = json.loads(out)
    duration = float(data["format"]["duration"])
    height = 0
    for s in data.get("streams", []):
        if s.get("codec_type") == "video":
            height = int(s.get("height") or 0)
    return duration, height


def run(cmd):
    log("מריץ: " + " ".join(str(c) for c in cmd[:6]) + " ...")
    subprocess.run(cmd, check=True)


def compress_and_strip(src: Path, out_dir: Path):
    duration, height = probe(src)
    size_mb = src.stat().st_size / 1024 / 1024
    strip_sec = max(30, int(STRIP_MINUTES * 60))
    log(f"משך {duration/60:.1f} דקות, גובה {height}, גודל {size_mb:.0f} MB, "
        f"יעד {TARGET_MB:.0f} MB, רצועה {STRIP_MINUTES} דקות")
    compressed = WORK / "compressed.mp4"
    if size_mb <= TARGET_MB * 1.05:
        log("הסרטון כבר בגודל היעד או קטן ממנו - בלי כיווץ")
        compressed = src
    else:
        total_kbps = TARGET_MB * 8 * 1024 / duration
        audio_kbps = 96 if total_kbps > 600 else (64 if total_kbps > 300 else 48)
        video_kbps = max(100, int(total_kbps - audio_kbps))
        if video_kbps < 700:
            scale_h = 480
        elif video_kbps < 1400:
            scale_h = 720
        else:
            scale_h = 1080
        vf = f"scale=-2:'min({scale_h},ih)'"
        run(["ffmpeg", "-y", "-i", str(src),
             "-vf", vf,
             "-c:v", "libx264", "-preset", "medium",
             "-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps*1.3)}k",
             "-bufsize", f"{int(video_kbps*2)}k",
             "-force_key_frames", f"expr:gte(t,n_forced*{strip_sec})",
             "-c:a", "aac", "-b:a", f"{audio_kbps}k",
             "-movflags", "+faststart", str(compressed)])
        log(f"אחרי כיווץ: {compressed.stat().st_size/1024/1024:.0f} MB")
    out_dir.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-i", str(compressed), "-c", "copy",
         "-f", "segment", "-segment_time", str(strip_sec),
         "-reset_timestamps", "1", str(out_dir / "strip-%02d.mp4")])
    strips = sorted(out_dir.glob("strip-*.mp4"))
    if not strips:
        raise SystemExit("החיתוך לרצועות לא יצר קבצים")
    log(f"נוצרו {len(strips)} רצועות")
    return strips


def build_html_parts(strips, title, out_dir: Path):
    total = len(strips)
    safe_title = html_mod.escape(title or "דער ירושלימער")
    names = []
    for i, strip in enumerate(strips, 1):
        name = f"part-{i:02d}.html"
        names.append(name)
        b64 = base64.b64encode(strip.read_bytes()).decode()
        nxt = f"part-{i+1:02d}.html" if i < total else ""
        onended = f"location.href='{nxt}'" if nxt else ""
        page = f"""<!DOCTYPE html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title} - חלק {i}/{total}</title>
<style>body{{margin:0;background:#111;color:#eee;font-family:sans-serif;text-align:center}}
video{{width:100%;max-height:88vh;background:#000}} .bar{{padding:10px}} a{{color:#8ecbff}}</style>
</head><body>
<div class="bar">{safe_title} - חלק {i} מתוך {total}</div>
<video controls autoplay playsinline onended="{onended}" src="data:video/mp4;base64,{b64}"></video>
<div class="bar">{'<a href="' + nxt + '">לחלק הבא</a>' if nxt else 'סוף הסרטון'}</div>
</body></html>"""
        (out_dir / name).write_text(page, encoding="utf-8")
        log(f"נבנה {name} ({(out_dir / name).stat().st_size/1024/1024:.1f} MB)")
    links = "".join(f'<p><a href="{n}">חלק {i}</a></p>' for i, n in enumerate(names, 1))
    index = f"""<!DOCTYPE html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>body{{background:#111;color:#eee;font-family:sans-serif;text-align:center;padding:24px}}
a{{color:#8ecbff;font-size:1.3rem}}</style></head><body>
<h2>{safe_title}</h2>
<p>{total} חלקים. פתח את חלק 1 והנגינה תעבור לבד לחלק הבא. כל הקבצים צריכים להישאר באותה תיקייה.</p>
{links}
</body></html>"""
    (out_dir / "index.html").write_text(index, encoding="utf-8")
    return ["index.html"] + names



def zip_html_parts(out_dir: Path, names, zip_name: str) -> Path:
    """אורז את קבצי ה-HTML לקובץ ZIP אחד להעלאה לדרייב."""
    zip_path = out_dir / zip_name
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in names:
            zf.write(out_dir / name, arcname=name)
    log(f"נארז ZIP: {zip_name} ({zip_path.stat().st_size/1024/1024:.0f} MB, {len(names)} קבצים בפנים)")
    return zip_path

def load_history():
    if HISTORY_FILE.exists():
        return {line.strip() for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines() if line.strip()}
    return set()


def save_history(item_id):
    with open(HISTORY_FILE, "a", encoding="utf-8") as fh:
        fh.write(item_id + "\n")


def process_episode(item_id, series_title, thumb_base, token, parent, history):
    video_url, page_title = find_video_url(item_id, thumb_base)
    title = series_title or page_title or f"סרטון {item_id}"
    folder_title = re.sub(r"[\\/:*?\"<>|]", " ", title).strip()[:80] or f"סרטון {item_id}"
    folder_name = f"{folder_title} ({item_id})"
    if item_id in history:
        log(f"מדלג, כבר בהיסטוריה: {title} (פריט {item_id})")
        return
    if folder_exists_anywhere(folder_name, token):
        log(f"מדלג, כבר עלה בעבר לדרייב: {title} (פריט {item_id})")
        save_history(item_id)
        return
    log(f"מטפל בפרק: {title} (פריט {item_id})")
    ep_work = WORK / item_id
    ep_work.mkdir(parents=True, exist_ok=True)
    src = ep_work / "source.mp4"
    download(video_url, src, referer=f"https://www.yiddish24.com/video/items/{SERIES_ID}/{item_id}")
    strips = compress_and_strip(src, ep_work / "strips")
    out_dir = ep_work / "html"
    out_dir.mkdir(exist_ok=True)
    files = build_html_parts(strips, title, out_dir)
    folder_id = create_folder(folder_name, parent, token)
    zip_path = zip_html_parts(out_dir, files, f"{folder_name}.zip")
    upload_to_drive(zip_path, token, folder_id)
    save_history(item_id)
    log(f"סיום פרק: {title} עלה לדרייב כ-ZIP עם {len(files)} קבצי HTML, נשמר בהיסטוריה")


def main():
    WORK.mkdir(exist_ok=True)
    episodes = find_latest(EPISODES)
    log(f"בודק {len(episodes)} פרקים אחרונים כדי לא לפספס")
    token = get_access_token()
    parent = get_daily_subfolder(token, "דער ירושלימער")
    history = load_history()
    log(f"בהיסטוריה כבר {len(history)} פרקים")
    for item_id, series_title, thumb_base in episodes:
        process_episode(item_id, series_title, thumb_base, token, parent, history)
    log("סיום: כל הפרקים האחרונים טופלו")


if __name__ == "__main__":
    main()
