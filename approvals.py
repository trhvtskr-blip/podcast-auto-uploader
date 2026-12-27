# ===== אישורים כלליים מהקו (שלוחה 4/5 שמיעה, 4/6 אישור, 4/7 ביטול) =====
# כל בקשת אישור של מויישה נרשמת ב-approvals_pending.json, למשל:
#   [{"type": "youtube", "description": "להוריד סרטון: ...", "url": "...", "title": "..."},
#    {"type": "workflow", "description": "להריץ בדיקת רדיו", "workflow": "radio-archive.yml"},
#    {"type": "delete", "description": "למחוק קובץ ישן", "path": "old.txt"},
#    {"type": "custom", "description": "כל דבר אחר שמויישה יבצע בעצמו"}]
# גם youtube_pending.txt הישן נקרא כבקשות יוטיוב.
# מצבים: announce = הקלטת רשימת הממתינים לשלוחה 4/5 (רק אם השתנתה)
#        approve  = ביצוע כל הממתינים (חיים לחץ 4 ואז 6)
#        reject   = ביטול כל הממתינים (חיים לחץ 4 ואז 7)
# מה שגיטהב לא יכול לבצע (custom, יוטיוב חסום) נרשם ב-approvals_approved.json
# ומויישה מבצע בבדיקה שלו. שלוחה 7 נשארת עדכונים בלבד.

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

import yemot_upload
import youtube_approve

PENDING_FILE = Path("approvals_pending.json")
APPROVED_FILE = Path("approvals_approved.json")
ANNOUNCE_HASH_FILE = Path("approvals_announce_hash.txt")
EXT = "4/5"
IL = timezone(timedelta(hours=2))


def log(msg):
    print(f"[אישורים] {msg}", flush=True)


def read_pending():
    items = []
    if PENDING_FILE.exists():
        try:
            items = json.loads(PENDING_FILE.read_text(encoding="utf-8") or "[]")
        except Exception as e:
            log(f"שגיאה בקריאת ממתינים: {e}")
    for yt in youtube_approve.read_pending():
        items.append({"type": "youtube", "url": yt["url"], "title": yt["title"],
                      "description": f"להוריד סרטון מיוטיוב: {yt['title']}"})
    return items


def write_pending(items):
    PENDING_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    # בקשות היוטיוב הישנות כבר נכללו ברשימה הכללית
    if youtube_approve.PENDING_FILE.exists():
        youtube_approve.PENDING_FILE.write_text("", encoding="utf-8")


def tts_upload(text):
    if not yemot_upload.enabled():
        log("אין סיסמת קו, מדלג על הקלטה")
        return
    from gtts import gTTS
    fd, out = tempfile.mkstemp(suffix=".mp3", prefix="appr_")
    os.close(fd)
    gTTS(text=text, lang="iw").save(out)
    stamp = datetime.now(IL).strftime("%Y%m%d%H%M%S")
    yemot_upload._upload_one(Path(out), EXT, stamp)
    Path(out).unlink(missing_ok=True)


def announce(items, force=False):
    digest = hashlib.sha256(json.dumps(items, ensure_ascii=False,
                                       sort_keys=True).encode()).hexdigest()
    if not force and ANNOUNCE_HASH_FILE.exists() and \
            ANNOUNCE_HASH_FILE.read_text(encoding="utf-8").strip() == digest:
        log("רשימת הממתינים לא השתנתה")
        return
    if not items:
        tts_upload("אין אישורים ממתינים.")
    else:
        lines = [f"יש {len(items)} בקשות שמחכות לאישור שלך."]
        for i, item in enumerate(items, 1):
            lines.append(f"בקשה {i}: {item.get('description', 'בקשה')}.")
        lines.append("לאישור הכול, חזרו לתפריט והקישו ארבע ואז שש. "
                     "לביטול הכול, הקישו ארבע ואז שבע.")
        tts_upload(" ".join(lines))
    ANNOUNCE_HASH_FILE.write_text(digest, encoding="utf-8")
    log(f"הוקלטו {len(items)} ממתינים לשלוחה {EXT}")


def dispatch_workflow(workflow):
    token = os.getenv("GH_TOKEN")
    repo = os.getenv("GITHUB_REPOSITORY", "trhvtskr-blip/podcast-auto-uploader")
    r = requests.post(
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json"},
        json={"ref": "main"}, timeout=30)
    return r.status_code in (200, 204)


def execute(item):
    """מחזיר True אם בוצע, False אם צריך את מויישה."""
    kind = item.get("type", "custom")
    if kind == "youtube":
        mp3 = youtube_approve.download_audio(item["url"])
        if not mp3:
            return False  # יוטיוב חסם את גיטהב
        title = item.get("title") or "סרטון מיוטיוב"
        youtube_approve.upload_drive(
            youtube_approve.make_strips_zip(mp3, title),
            youtube_approve.drive_token())
        youtube_approve.upload_line(mp3, title)
        return True
    if kind == "workflow":
        return dispatch_workflow(item["workflow"])
    if kind == "delete":
        path = Path(item["path"])
        if path.exists() and ".github" not in path.parts:
            path.unlink()
        return True
    return False  # custom: מויישה מבצע


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "announce"
    items = read_pending()
    if mode == "announce":
        announce(items)
        return
    if mode == "reject":
        write_pending([])
        announce([], force=True)
        if items:
            yemot_upload.announce_update(
                f"בוטלו {len(items)} בקשות אישור מהקו.")
        log("בוטל הכול")
        return
    # approve
    if not items:
        log("אין ממתינים לאישור")
        return
    for_moyshe, done = [], 0
    for item in items:
        try:
            if execute(item):
                done += 1
                log(f"בוצע: {item.get('description')}")
            else:
                for_moyshe.append(item)
                log(f"עובר למויישה: {item.get('description')}")
        except Exception as e:
            log(f"נכשל ({item.get('description')}): {e}")
            for_moyshe.append(item)
    write_pending([])
    if for_moyshe:
        APPROVED_FILE.write_text(json.dumps(
            {"approved_at": datetime.now(IL).strftime("%Y-%m-%d %H:%M:%S"),
             "items": for_moyshe}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    announce([], force=True)
    yemot_upload.announce_update(
        f"אישרת מהקו {len(items)} בקשות. {done} בוצעו מיד"
        + (f", {len(for_moyshe)} מויישה יבצע בהמשך." if for_moyshe else "."))


if __name__ == "__main__":
    main()
