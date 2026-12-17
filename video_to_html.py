#!/usr/bin/env python3
"""הפעלה אחת לכל הסרטונים: מכווץ, חותך לרצועות, מטמיע ב-HTML ומעלה לדרייב.

מקורות:
- yiddish24: הפרקים האחרונים של "דער ירושלימער" (עם היסטוריה, מדלג על מה שכבר עלה).
- drive: סרטון מהדרייב לפי שם קובץ - גם קבצים שלך וגם קבצים ששותפו איתך.
  התוצאה עולה לתיקיית היום / סרטונים מהמחשב / שם הסרטון.

אפשר להפעיל גם דרך קובץ video_trigger.txt:
שורה 1: yiddish24 או drive
שורה 2: שם קובץ בדרייב (רק ל-drive)
שורה 3 (רשות): גודל יעד במגה
שורה 4 (רשות): אורך רצועה בדקות
שורה 5 (רשות): כמה פרקים לבדוק (רק ל-yiddish24)
"""
import os
import re
from pathlib import Path

import requests

import yiddish24_video as core

WORK = Path("/tmp/video_to_html_work")
WORK.mkdir(parents=True, exist_ok=True)
core.WORK = WORK


def read_request():
    source = os.getenv("SOURCE", "").strip().lower()
    name = os.getenv("DRIVE_FILE_NAME", "").strip()
    target = os.getenv("TARGET_MB", "").strip()
    strip = os.getenv("STRIP_MINUTES", "").strip()
    episodes = os.getenv("EPISODES", "").strip()
    if not source:
        trigger = Path("video_trigger.txt")
        if trigger.exists():
            lines = [ln.strip() for ln in trigger.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if lines:
                source = lines[0].lower()
            if len(lines) > 1 and not name:
                name = lines[1]
            if len(lines) > 2 and not target:
                target = lines[2]
            if len(lines) > 3 and not strip:
                strip = lines[3]
            if len(lines) > 4 and not episodes:
                episodes = lines[4]
    if target:
        core.TARGET_MB = float(target)
    if strip:
        core.STRIP_MINUTES = float(strip)
    if episodes:
        core.EPISODES = max(1, int(float(episodes)))
    return source or "yiddish24", name


def find_drive_file(name, token):
    m = re.search(r"/file/d/([\w-]{10,})", name) or re.search(r"[?&]id=([\w-]{10,})", name)
    if m:
        file_id = m.group(1)
        r = requests.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            headers={"Authorization": f"Bearer {token}"},
            params={"fields": "id,name,size,mimeType"},
            timeout=60,
        )
        if r.status_code == 404:
            raise SystemExit("הקישור לא נמצא בדרייב או שאין לך גישה אליו")
        r.raise_for_status()
        chosen = r.json()
        core.log(f"מהקישור: {chosen['name']} ({int(chosen.get('size', 0)) / 1024 / 1024:.0f} MB)")
        return chosen
    safe = name.replace("'", "\\'")
    q = f"name contains '{safe}' and trashed = false"
    r = requests.get(
        "https://www.googleapis.com/drive/v3/files",
        headers={"Authorization": f"Bearer {token}"},
        params={"q": q, "fields": "files(id,name,size,mimeType,modifiedTime)",
                "orderBy": "modifiedTime desc", "pageSize": 20},
        timeout=60,
    )
    r.raise_for_status()
    files = [f for f in r.json().get("files", [])
             if f.get("mimeType", "").startswith("video/")
             or f["name"].lower().endswith((".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v"))]
    if not files:
        raise SystemExit(f"לא נמצא בדרייב סרטון עם שם שמכיל: {name}")
    exact = [f for f in files if f["name"].lower() == name.lower()]
    chosen = exact[0] if exact else files[0]
    core.log(f"נמצאו {len(files)} מועמדים, נבחר: {chosen['name']} "
             f"({int(chosen.get('size', 0)) / 1024 / 1024:.0f} MB)")
    return chosen


def download_drive_file(file_id, dest, token):
    with requests.get(
        f"https://www.googleapis.com/drive/v3/files/{file_id}",
        headers={"Authorization": f"Bearer {token}"},
        params={"alt": "media"}, stream=True, timeout=120,
    ) as r:
        r.raise_for_status()
        done = 0
        with open(dest, "wb") as fh:
            for chunk in r.iter_content(1024 * 1024):
                if chunk:
                    fh.write(chunk)
                    done += len(chunk)
                    if done % (100 * 1024 * 1024) < 1024 * 1024:
                        core.log(f"הורדו {done / 1024 / 1024:.0f} MB")
    core.log(f"ההורדה הסתיימה: {dest.stat().st_size / 1024 / 1024:.0f} MB")


def process_drive_file(name):
    if not name:
        raise SystemExit("לא ניתן שם קובץ. מלא את שדה שם הקובץ בהפעלה.")
    core.log(f"מחפש בדרייב: {name} | יעד {core.TARGET_MB:.0f} MB | רצועה {core.STRIP_MINUTES} דקות")
    token = core.get_access_token()
    chosen = find_drive_file(name, token)
    stem = Path(chosen["name"]).stem
    src = WORK / ("source" + Path(chosen["name"]).suffix.lower())
    download_drive_file(chosen["id"], src, token)
    out_dir = WORK / "parts"
    strips = core.compress_and_strip(src, out_dir)
    names = core.build_html_parts(strips, stem, out_dir)
    parent = core.get_daily_subfolder(token, "סרטונים מהמחשב")
    folder_id = core.get_or_create_folder(stem, parent, token)
    zip_path = core.zip_html_parts(out_dir, names, f"{stem}.zip")
    core.upload_to_drive(zip_path, token, folder_id)
    core.log(f"עלה לדרייב כ-ZIP: {zip_path.name}")
    core.log(f"סיום: {stem} - {len(names) - 1} חלקים בתיקיית היום / סרטונים מהמחשב / {stem}")




def main():
    source, name = read_request()
    core.log(f"מקור: {source} | יעד {core.TARGET_MB:.0f} MB | רצועה {core.STRIP_MINUTES} דקות")
    if source == "drive":
        process_drive_file(name)
    elif source == "yiddish24":
        core.WORK = Path("yiddish24_work")
        core.main()
    else:
        raise SystemExit(f"מקור לא מוכר: {source} (אפשר yiddish24 או drive)")


if __name__ == "__main__":
    main()
