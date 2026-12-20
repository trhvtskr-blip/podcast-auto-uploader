import os
import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests

# ===== גלי ישראל - כבר מודבק, לא לגעת =====
STREAM_URL = "https://cdn.cybercdn.live/Galei_Israel/Live/icecast.audio"

# תוכניות - שעות ישראל
PROGRAMS = {
    "sharon_gal": {
        "hebrew": "שרון גל",
        "start_hour": 8,
        "start_min": 0,
        "end_hour": 9,
        "end_min": 0,
    },
    "patehi_zamri": {
        "hebrew": "פתחי וזמרי",
        "start_hour": 10,
        "start_min": 0,
        "end_hour": 12,
        "end_min": 0,
    },
}

def log(msg):
    print(msg, flush=True)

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
        json={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]

def get_daily_subfolder(token, program_hebrew):
    # מבנה שחיים ביקש: בחוץ תיקיית רדיו, בתוכה תיקייה לכל תוכנית,
    # ובתוכה תיקייה לכל יום עם תאריך: רדיו/פתחי וזמרי/20-12-2026
    today = (datetime.now() + timedelta(hours=2)).strftime("%d-%m-%Y")
    parent_id = "root"
    for name in ("רדיו", program_hebrew, today):
        folder_id = find_folder(name, parent_id, token)
        if not folder_id:
            folder_id = create_folder(name, parent_id, token)
            log(f"נוצרה תיקייה חדשה: {name}")
        parent_id = folder_id
    return parent_id

def upload_to_drive(file_path, token, folder_id):
    metadata = {"name": Path(file_path).name, "parents": [folder_id]}
    files = {
        "metadata": ("metadata", json.dumps(metadata), "application/json"),
        "file": (Path(file_path).name, open(file_path, "rb"), "application/octet-stream"),
    }
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
        headers=headers, files=files, timeout=900)
    r.raise_for_status()
    log(f"עלה לדרייב: {Path(file_path).name}")

def main():
    program = os.getenv("PROGRAM", "sharon_gal").strip()
    if program not in PROGRAMS:
        log(f"תוכנית לא מוכרת: {program}")
        return

    # רק ראשון עד חמישי - שישי ושבת לא מקליט
    now_israel = datetime.now(timezone.utc) + timedelta(hours=2)
    weekday = now_israel.weekday()  # 0=שני ... 4=שישי, 5=שבת, 6=ראשון
    if weekday in (4, 5):
        log("היום שישי / שבת - לא מקליט")
        return

    info = PROGRAMS[program]
    hebrew_name = info["hebrew"]
    log(f"מתחיל הקלטה: {hebrew_name}")

    today = now_israel.date()
    start_dt = datetime(today.year, today.month, today.day, info["start_hour"], info["start_min"], tzinfo=timezone.utc) - timedelta(hours=2)
    # start_dt הוא בזמן UTC - כי ישראל = UTC+2
    # אם כבר עברנו את שעת ההתחלה, מתחילים עכשיו
    # אם עדיין לא הגענו, מחכים לשעת התחלה? לא - מקליטים מעכשיו עד הסוף עם באפר
    end_dt = datetime(today.year, today.month, today.day, info["end_hour"], info["end_min"], tzinfo=timezone.utc) - timedelta(hours=2)
    # end_dt ב-UTC
    # תיקון: בונים נכון עם ישראל
    start_israel = datetime(today.year, today.month, today.day, info["start_hour"], info["start_min"])
    end_israel = datetime(today.year, today.month, today.day, info["end_hour"], info["end_min"])
    start_utc = start_israel - timedelta(hours=2)
    end_utc = end_israel - timedelta(hours=2)
    # מוסיפים timezone
    start_utc = start_utc.replace(tzinfo=timezone.utc)
    end_utc = end_utc.replace(tzinfo=timezone.utc)

    now_utc = datetime.now(timezone.utc)
    if now_utc >= end_utc:
        log("התוכנית כבר נגמרה היום - לא מקליט")
        return

    # כמה שניות להקליט עד סוף התוכנית
    duration = int((end_utc - now_utc).total_seconds())
    log(f"מקליט {duration} שניות עד סוף התוכנית {hebrew_name} - סוף ב-{info['end_hour']:02d}:{info['end_min']:02d} ישראל")

    raw_file = Path(f"raw_{program}.mp3")
    # הקלטה עם ffmpeg מהזרם החי
    cmd_record = [
        "ffmpeg", "-y",
        "-i", STREAM_URL,
        "-t", str(duration),
        "-c", "copy",
        str(raw_file)
    ]
    log("מריץ הקלטה...")
    subprocess.run(cmd_record, check=False)

    if not raw_file.exists() or raw_file.stat().st_size < 1000:
        log("הקובץ שהוקלט ריק או קטן מדי - משהו נכשל בהקלטה")
        return

    # חיתוך: אם התחלנו לפני התוכנית (באפר של 2.5 שעות), חותכים את ההתחלה
    # כמה שניות מההקלטה צריך לדלג כדי להגיע להתחלת התוכנית
    skip_seconds = 0
    if now_utc < start_utc:
        skip_seconds = int((start_utc - now_utc).total_seconds())
        log(f"חותך {skip_seconds} שניות של באפר מההתחלה")

    date_str = now_israel.strftime("%d-%m-%Y")
    final_name = f"גלי ישראל - {hebrew_name} - {date_str}.mp3"
    final_file = Path(final_name)

    if skip_seconds > 5:
        cmd_trim = [
            "ffmpeg", "-y",
            "-ss", str(skip_seconds),
            "-i", str(raw_file),
            "-c", "copy",
            str(final_file)
        ]
        subprocess.run(cmd_trim, check=False)
    else:
        # התחלנו אחרי תחילת התוכנית - לוקחים כמו שהוא
        raw_file.rename(final_file)

    # מוחק את קובץ הגלם
    try:
        if raw_file.exists():
            raw_file.unlink()
    except:
        pass

    if not final_file.exists():
        log("שגיאה - לא נוצר קובץ סופי")
        return

    log(f"קובץ סופי מוכן: {final_name} - גודל {final_file.stat().st_size / 1024 / 1024:.1f} מגה")

    # העלאה לדרייב - לתוך תיקיית היום / רדיו
    token = get_access_token()
    folder_id = get_daily_subfolder(token, hebrew_name)
    upload_to_drive(final_file, token, folder_id)

    # מוחק מהמחשב של גיטהאב - לא שומר שם
    try:
        final_file.unlink()
    except:
        pass

    log("סיום רדיו")

if __name__ == "__main__":
    main()
