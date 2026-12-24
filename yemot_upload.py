# ===== העלאה אוטומטית לקו ימות המשיח של חיים (0772520521) =====
# אותו קובץ שיורד מהמקור עולה גם לדרייב וגם לקו, במקביל.
# כישלון בקו לא מפיל כלום: הכול כאן בתוך try/except, וההיסטוריה
# הנפרדת (yemot_history.txt) גורמת לריצה הבאה לנסות שוב רק את הקו,
# בלי כפילות בדרייב.
# הסיסמה לא נמצאת בקוד: היא סוד GitHub בשם YEMOT_PASSWORD שחיים
# מדביק בעצמו. אם הסוד חסר, המודול מדלג בשקט.
#
# API ימות (אומת מפורום ה-API הרשמי apiforum.yemot.tel, 24-12-2026):
# POST multipart ל-https://www.call2all.co.il/ym/api/UploadFile
# token = מספר מערכת:סיסמה, path = ivr2:1/1/000.wav, convertAudio=1,
# מגבלת גודל 50MB, לכן דוחסים ל-64k מונו לפני ההעלאה.

import os
from datetime import datetime, timedelta, timezone
import subprocess
import tempfile
from pathlib import Path

import requests

SYSTEM_NUMBER = "0772520521"
API_URL = "https://www.call2all.co.il/ym/api/UploadFile"
HISTORY_FILE = Path("yemot_history.txt")
MAX_BYTES = 49 * 1024 * 1024  # מתחת למגבלת 50MB של ימות


def log(msg):
    print(f"[קו] {msg}", flush=True)


def enabled():
    return bool(os.getenv("YEMOT_PASSWORD", "").strip())


def _token():
    return f"{SYSTEM_NUMBER}:{os.getenv('YEMOT_PASSWORD', '').strip()}"


def load_history():
    if HISTORY_FILE.exists():
        return set(HISTORY_FILE.read_text(encoding="utf-8").splitlines())
    return set()


def _record(history, key):
    history.add(key)
    HISTORY_FILE.write_text("\n".join(sorted(history)) + "\n", encoding="utf-8")


def needs_upload(history, key):
    """האם צריך לנסות להעלות לקו: רק אם יש סיסמה ועוד לא עלה."""
    return enabled() and key not in history


def _duration_seconds(src):
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(src)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        return float(p.stdout.decode().strip() or 0)
    except Exception:
        return 0


def _compress_64k(src):
    """דחיסה למונו מתחת ל-50MB: 64k לפרק רגיל, ופחות לפרק ארוך
    (למשל היידה של שעתיים) כדי שייכנס במגבלה של ימות."""
    duration = _duration_seconds(src)
    bitrate = 64
    if duration > 0:
        fits = int(MAX_BYTES * 8 * 0.95 / duration / 1000)
        bitrate = max(24, min(64, fits))
    fd, out = tempfile.mkstemp(suffix=".mp3", prefix="yemot_")
    os.close(fd)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(src), "-ac", "1", "-c:a", "libmp3lame",
         "-b:a", f"{bitrate}k", out],
        check=True, timeout=900)
    return Path(out)


def _upload_one(local_path, extension, file_name):
    """מעלה קובץ אחד לשלוחה, למשל extension='1/1', file_name='000'.
    מחליף את הקובץ הקיים באותו שם, ככה שבשלוחה תמיד האחרון."""
    path = f"ivr2:{extension}/{file_name}.wav"
    data = {"token": _token(), "path": path, "convertAudio": "1"}
    # שם שדה הקובץ לא מתועד רשמית: בפורום מופיע גם file וגם upload.
    # מנסים file, ואם השרת אומר שלא נמצא קובץ (107), מנסים upload.
    for field in ("file", "upload"):
        with open(local_path, "rb") as fh:
            r = requests.post(
                API_URL, data=data,
                files={field: (f"{file_name}.mp3", fh, "audio/mpeg")},
                timeout=900)
        body = r.text[:500]
        if r.status_code == 200 and '"messageCode":107' not in body.replace(" ", ""):
            if '"responseStatus":"ERROR"' in body.replace(" ", ""):
                raise RuntimeError(f"ימות החזיר שגיאה: {body}")
            log(f"עלה לקו: שלוחה {extension} קובץ {file_name}")
            return
        log(f"ניסיון עם שדה {field} לא עבר ({r.status_code}): {body}")
    raise RuntimeError("ההעלאה לקו נכשלה בשני שמות השדה")


def _title_announcement(title, podcast_name):
    """תקליט כותרת הפרק בקול, עם gTTS חינמי בלי מפתח.
    מחזיר נתיב לקובץ או None אם נכשל."""
    try:
        from gtts import gTTS
        fd, out = tempfile.mkstemp(suffix=".mp3", prefix="yemot_title_")
        os.close(fd)
        gTTS(text=f"{podcast_name}. {title}", lang="iw").save(out)
        if Path(out).stat().st_size == 0:
            return None
        return Path(out)
    except Exception as e:
        log(f"תקליט הכותרת נכשל ({e}) - מעלה את הפרק בלי תקליט")
        return None


def upload_radio(src, extension, history, key, label):
    """תוכנית רדיו לשלוחה שלה כקובץ 000, בלי תקליט כותרת.
    לא זורק חריגות החוצה: כישלון רק נרשם בלוג וינוסה שוב בריצה הבאה."""
    if not needs_upload(history, key):
        return
    tmp = None
    try:
        tmp = _compress_64k(src)
        if tmp.stat().st_size > MAX_BYTES:
            raise RuntimeError("הקובץ עדיין גדול מ-50MB אחרי דחיסה")
        _upload_one(tmp, extension, "000")
        _record(history, key)
        log(f"{label}: עלה לקו לשלוחה {extension}")
        announce_update(f"עלתה תוכנית חדשה של {label} בשלוחה {extension.replace(chr(47), chr(32))}")
    except Exception as e:
        log(f"{label}: העלאה לקו נכשלה, הדרייב לא נפגע, ננסה שוב בריצה הבאה - {e}")
    finally:
        if tmp and tmp.exists():
            tmp.unlink()


def upload_podcast(src, extension, history, key, podcast_name, title):
    """פרק פודקאסט לשלוחה שלו: קודם הפרק כ-001, ואז תקליט כותרת כ-000,
    כדי שלא יישאר תקליט של פרק חדש מעל פרק ישן אם ההעלאה נכשלה באמצע.
    לא זורק חריגות החוצה."""
    if not needs_upload(history, key):
        return
    tmp = None
    title_file = None
    try:
        tmp = _compress_64k(src)
        if tmp.stat().st_size > MAX_BYTES:
            raise RuntimeError("הקובץ עדיין גדול מ-50MB אחרי דחיסה")
        _upload_one(tmp, extension, "001")
        title_file = _title_announcement(title, podcast_name)
        if title_file:
            _upload_one(title_file, extension, "000")
        _record(history, key)
        log(f"{podcast_name}: הפרק עלה לקו לשלוחה {extension}")
        announce_update(f"עלה פרק חדש של {podcast_name} בשלוחה {extension.replace(chr(47), chr(32))}. {title}")
    except Exception as e:
        log(f"{podcast_name}: העלאה לקו נכשלה, הדרייב לא נפגע, ננסה שוב בריצה הבאה - {e}")
    finally:
        for p in (tmp, title_file):
            if p and Path(p).exists():
                Path(p).unlink()

def announce_update(text):
    """תקליט עדכון לשלוחה 7: מתחיל בשעה, כדי שחיים ידע אם כבר שמע.
    מחליף את העדכון הקודם. כישלון לא מפיל כלום."""
    try:
        from gtts import gTTS
        now = datetime.now(timezone.utc) + timedelta(hours=2)
        spoken = f"עדכון מהשעה {now.hour} ו-{now.minute:02d} דקות. {text}"
        fd, out = tempfile.mkstemp(suffix=".mp3", prefix="yemot_update_")
        os.close(fd)
        gTTS(text=spoken, lang="iw").save(out)
        _upload_one(Path(out), "7", now.strftime("%Y%m%d%H%M%S"))
        Path(out).unlink()
        log(f"עדכון עלה לשלוחה 7: {text}")
    except Exception as e:
        log(f"עדכון לשלוחה 7 נכשל: {e}")

