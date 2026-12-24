import os
import re
import json
import shutil
import subprocess
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests

import yemot_upload

# ===== גלי ישראל - הורדה מהאתר (ארכיון) במקום הקלטה חיה =====
# האתר מעלה כל תוכנית מלאה בלי פרסומות. הסקריפט מוצא את כתובת
# הקובץ בדף התוכנית (כמו F12), מוריד, חותך לרצועות של 4:15
# עם חפיפה של שנייה, ומעלה ZIP אחד לדרייב: תוכניות/<תאריך> (מבנה שחיים ביקש 21-12-2026)

PROGRAMS = {
    "sharon_gal": {"hebrew": "שרון גל", "page_id": 3, "prefix": "saron", "yemot_ext": "1/1"},
    "shay_goldstein": {"hebrew": "שי גולדשטיין", "page_id": 3193, "prefix": "sai", "yemot_ext": "1/2"},
    "patehi_zamri": {"hebrew": "פתחי וזמרי", "page_id": 1, "prefix": "fat", "yemot_ext": "1/3"},
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "he-IL,he;q=0.9,en;q=0.8",
}

HISTORY_FILE = Path("archive_history.txt")

STRIP_LEN = 255      # 4:15 דקות
STRIP_STEP = 254     # חפיפה של שנייה אחת


def log(msg):
    print(msg, flush=True)


def israel_today():
    return (datetime.now(timezone.utc) + timedelta(hours=2)).date()


def find_archive_url(page_id, date_str):
    """date_str בפורמט DD.MM.YYYY - מחפש בדף התוכנית את הקובץ המלא של אותו יום"""
    r = requests.get(f"https://gly.co.il/program?id={page_id}",
                     headers=HEADERS, timeout=60)
    if r.status_code != 200:
        log(f"דף התוכנית חסום ({r.status_code}) - מנסה כתובת קובץ ישירה")
        return None
    text = r.text
    # כל פריט בדף: כתובת קובץ, האם תוכנית מלאה, תאריך
    pattern = re.compile(
        r'"item_stream_url":"(?P<url>[^"]+)"[^}]*?'
        r'"isFullProgram":(?P<full>true|false)[^}]*?'
        r'"itemDate":"(?P<date>[^"]+)"'
    )
    for m in pattern.finditer(text):
        if m.group("full") == "true" and m.group("date") == date_str:
            return m.group("url")
    return None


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
    q = f"name='{name}' and mimeType='application/vnd.google-apps.folder' and '{parent_id}' in parents and trashed=false"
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


def get_daily_subfolder(token, program_hebrew, date_folder):
    parent_id = "root"
    for name in ("תוכניות", date_folder):
        folder_id = find_folder(name, parent_id, token)
        if not folder_id:
            folder_id = create_folder(name, parent_id, token)
            log(f"נוצרה תיקייה חדשה: {name}")
        parent_id = folder_id
    return parent_id


def file_exists_in_folder(name, folder_id, token):
    q = f"name='{name}' and '{folder_id}' in parents and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files",
                     headers={"Authorization": f"Bearer {token}"},
                     params={"q": q, "fields": "files(id,name,size)"}, timeout=30)
    return len(r.json().get("files", [])) > 0


def upload_to_drive(file_path, token, folder_id):
    metadata = {"name": Path(file_path).name, "parents": [folder_id]}
    with open(file_path, "rb") as fh:
        files = {
            "metadata": ("metadata", json.dumps(metadata), "application/json"),
            "file": (Path(file_path).name, fh, "application/octet-stream"),
        }
        r = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
            headers={"Authorization": f"Bearer {token}"}, files=files, timeout=1800)
    r.raise_for_status()
    log(f"עלה לדרייב: {Path(file_path).name}")


def download(url, dest):
    with requests.get(url, headers=HEADERS,
                      stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                fh.write(chunk)


def duration_seconds(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)])
    return float(out.decode().strip())


def cut_strips(src, label, date_folder, zip_name):
    dur = duration_seconds(src)
    log(f"אורך התוכנית: {dur / 60:.1f} דקות")
    if dur < 1800:
        raise RuntimeError("הקובץ קצר מדי - כנראה לא התוכנית המלאה")
    strips_dir = Path("strips_tmp")
    shutil.rmtree(strips_dir, ignore_errors=True)
    strips_dir.mkdir()
    starts = list(range(0, int(dur), STRIP_STEP))
    for i, s in enumerate(starts, 1):
        out = strips_dir / f"{label} {date_folder} - חלק {i:02d}.mp3"
        # כיווץ ל-96k: רצועה של 4:15 יוצאת כ-3 מגה במקום כ-10,
        # מספיק לדיבור ומקל על ההעברה לטלפון הכשר (בקשת חיים 21-12-2026)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-ss", str(s), "-i", str(src), "-t", str(STRIP_LEN),
             "-c:a", "libmp3lame", "-b:a", "96k", str(out)], check=True)
    with zipfile.ZipFile(zip_name, "w", zipfile.ZIP_STORED) as z:
        for f in sorted(strips_dir.iterdir()):
            z.write(f, f.name)
    shutil.rmtree(strips_dir)
    log(f"נחתכו {len(starts)} רצועות לתוך {zip_name}")
    return zip_name


def load_history():
    if HISTORY_FILE.exists():
        return set(HISTORY_FILE.read_text(encoding="utf-8").splitlines())
    return set()


def save_history(history):
    HISTORY_FILE.write_text("\n".join(sorted(history)) + "\n", encoding="utf-8")


def process_program(key, date_obj, token, history, yemot_history):
    info = PROGRAMS[key]
    hebrew = info["hebrew"]
    date_folder = date_obj.strftime("%d-%m-%Y")
    date_site = date_obj.strftime("%d.%m.%Y")
    zip_name = f"גלי ישראל - {hebrew} - {date_folder} - רצועות.zip"

    line = f"{date_folder} {hebrew}"
    # היסטוריית הקו נפרדת: אם הדרייב כבר קיבל אבל הקו לא, מורידים שוב
    # מהאתר ומעלים רק לקו, בלי כפילות בדרייב
    yemot_key = f"רדיו {hebrew} {date_folder}"
    yemot_needed = yemot_upload.needs_upload(yemot_history, yemot_key)
    drive_done = line in history
    if drive_done and not yemot_needed:
        log(f"{hebrew}: כבר בהיסטוריה ({line}) - מדלג, גם אם נמחק מהדרייב")
        return

    folder_id = get_daily_subfolder(token, hebrew, date_folder)
    if not drive_done and file_exists_in_folder(zip_name, folder_id, token):
        log(f"{hebrew}: כבר יש ZIP בדרייב להיום - רושם בהיסטוריה")
        history.add(line)
        drive_done = True
        if not yemot_needed:
            return

    url = find_archive_url(info["page_id"], date_site)
    if not url:
        # גיבוי: כתובת ישירה לפי הדפוס הקבוע של האתר
        direct = ("https://galei-israel-od.streamgates.net/Galei_Israel_OD/Audio/"
                  f"{info['prefix']}{date_obj.strftime('%d%m%y')}.mp3")
        head = requests.head(direct, headers=HEADERS, timeout=30, allow_redirects=True)
        if head.status_code == 200:
            url = direct
            log(f"{hebrew}: נמצא קובץ בכתובת ישירה")
    if not url:
        log(f"{hebrew}: התוכנית המלאה של {date_site} עוד לא עלתה לאתר - ננסה שוב בניסיון הבא")
        return
    log(f"{hebrew}: נמצא קובץ באתר: {url}")

    src = Path(f"{key}.mp3")
    download(url, src)
    log(f"{hebrew}: ירד {src.stat().st_size / 1e6:.0f} מגה")

    if not drive_done:
        cut_strips(src, hebrew, date_folder, zip_name)
        upload_to_drive(zip_name, token, folder_id)
        history.add(line)
        log(f"{hebrew}: גמור - תוכניות/{date_folder}")
    # לקו אחרי הדרייב, מבודד: כישלון בקו לא מפיל כלום
    yemot_upload.upload_radio(src, info["yemot_ext"], yemot_history, yemot_key, hebrew)


def main():
    # PROGRAM=all (ברירת מחדל) בודק את כל התוכניות; DATE=DD-MM-YYYY לבדיקה
    program = os.getenv("PROGRAM", "all").strip()
    date_env = os.getenv("DATE", "").strip()
    if date_env:
        date_obj = datetime.strptime(date_env, "%d-%m-%Y").date()
    else:
        date_obj = israel_today()

    if date_obj.weekday() in (4, 5) and not date_env:
        log("היום שישי / שבת - לא מוריד")
        return

    keys = list(PROGRAMS) if program == "all" else [program]
    history = load_history()
    yemot_history = yemot_upload.load_history()
    token = get_access_token()
    for key in keys:
        if key not in PROGRAMS:
            log(f"תוכנית לא מוכרת: {key}")
            continue
        try:
            process_program(key, date_obj, token, history, yemot_history)
        except Exception as e:
            log(f"{PROGRAMS[key]['hebrew']}: שגיאה - {e}")
    save_history(history)


if __name__ == "__main__":
    main()
