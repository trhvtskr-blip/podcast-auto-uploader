# ===== ערוצי טלגרם לקו ימות המשיח של חיים (0772520521) =====
# כל פוסט חדש בערוץ מוקרא בקול של גוגל (gTTS, קול 3 שחיים בחר)
# ועולה לשלוחת הערוץ כקובץ בשם זמן הפרסום (YYYYMMDDHHMMSS).
# הודעות ישנות לא נמחקות ולא נדרסות: מעלים רק פוסטים שטרם עלו,
# לפי מזהה הפוסט בטלגרם שנשמר ב-state. עם start=max בשלוחה
# החדש מתנגן ראשון והישנים אחריו. פוסט עם וידאו: הטקסט מוקרא
# קודם, ואחריו שומעים את הקול של הוידאו. כישלון לא מפיל כלום.

import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

import yemot_upload

CHANNELS = [
    {"name": "עמית סגל", "username": "amitsegal", "ext": "6/1"},
    {"name": "ינון מגל", "username": "yinonews", "ext": "6/2"},
    {"name": "יותם זמרי", "username": "Yotamzimritelegram", "ext": "6/3"},
    {"name": "חדשות הפרגוד", "username": "Moshepargod", "ext": "6/4"},
    {"name": "תמיר מורג", "username": "tamirmorag14", "ext": "6/5"},
    {"name": "שלמה פילבר", "username": "filbers", "ext": "6/6"},
    {"name": "הימין הלא מתנצל של הצל", "username": "TheBigBadShadow", "ext": "6/7"},
    {"name": "אריאל כהנא", "username": "Ariel_Kahana", "ext": "6/8"},
    {"name": "אלי ציפורי", "username": "Eli_tsipori", "ext": "6/9"},
]
MAX_POSTS = 15
MAX_SEEN = 500
STATE_FILE = Path("telegram_yemot_state.json")
ISRAEL = ZoneInfo("Asia/Jerusalem")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://t.me/",
}


def log(msg):
    print(f"[טלגרם-קו] {msg}", flush=True)


def parse_post_time(div):
    """זמן פרסום הפוסט כשעון ישראל, או None אם לא נמצא."""
    time_tag = div.find("time")
    raw = time_tag.get("datetime") if time_tag else None
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ISRAEL)


def fetch_posts(username):
    """15 הפוסטים האחרונים, מהישן לחדש, עם מזהה וזמן פרסום."""
    r = requests.get(f"https://t.me/s/{username}", headers=HEADERS, timeout=60)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    posts = []
    for div in soup.find_all("div", class_="tgme_widget_message"):
        text_div = div.find("div", class_="tgme_widget_message_text")
        text = text_div.get_text("\n", strip=True) if text_div else ""
        video_url = None
        for v in div.find_all("video"):
            if v.get("src"):
                video_url = v["src"]
                break
        if not (text or video_url):
            continue
        published = parse_post_time(div)
        post_id = div.get("data-post") or ""
        if not post_id:
            basis = f"{published.isoformat() if published else ''}|{text}|{video_url or ''}"
            post_id = "h:" + hashlib.sha256(basis.encode()).hexdigest()[:24]
        posts.append({"id": post_id, "text": text, "video": video_url,
                      "published": published})
    return posts[-MAX_POSTS:]


def clean_text(text):
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[@#][\w_]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:1500]


def tts_file(text):
    from gtts import gTTS
    fd, out = tempfile.mkstemp(suffix=".mp3", prefix="tg_tts_")
    os.close(fd)
    gTTS(text=text, lang="iw").save(out)
    return Path(out)


def video_audio(url):
    r = requests.get(url, headers=HEADERS, timeout=300)
    r.raise_for_status()
    fd, vid = tempfile.mkstemp(suffix=".mp4", prefix="tg_vid_")
    os.close(fd)
    Path(vid).write_bytes(r.content)
    fd, out = tempfile.mkstemp(suffix=".mp3", prefix="tg_aud_")
    os.close(fd)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", vid,
         "-vn", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", out],
        check=True, timeout=600)
    os.remove(vid)
    return Path(out)


def spoken_intro(channel_name, published):
    if published:
        return f"{channel_name}. בשעה {published.hour} ו-{published.minute:02d} דקות."
    return f"{channel_name}."


def make_audio(channel_name, post):
    """קובץ שמע לפוסט: שם ערוץ ושעת פרסום, טקסט, ואז קול הוידאו."""
    intro = spoken_intro(channel_name, post["published"])
    text = clean_text(post["text"])
    if post["video"]:
        aud = video_audio(post["video"])
        spoken = f"{intro} {text}".strip()
        head = tts_file(spoken)
        fd, out = tempfile.mkstemp(suffix=".mp3", prefix="tg_both_")
        os.close(fd)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(head), "-i", str(aud),
             "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1",
             "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", out],
            check=True, timeout=600)
        head.unlink()
        aud.unlink()
        return Path(out)
    if not text:
        return None
    return tts_file(f"{intro} {text}")


def file_name_for(post, index, used_names):
    """שם קובץ לפי זמן הפרסום; בלי זמן - זמן ההעלאה + אינדקס.
    אם השם תפוס, מזיזים בשניות כדי לא לדרוס קובץ ישן."""
    base = post["published"] or (datetime.now(ISRAEL) + timedelta(seconds=index))
    name = base.strftime("%Y%m%d%H%M%S")
    while name in used_names:
        base += timedelta(seconds=1)
        name = base.strftime("%Y%m%d%H%M%S")
    return name


def old_fingerprint(posts):
    """הטביעה מהגרסה הקודמת, לזיהוי מצב ישן ב-state."""
    old = [{"text": p["text"], "video": p["video"]} for p in reversed(posts)]
    return hashlib.sha256(
        json.dumps({"v": 2, "posts": old}, ensure_ascii=False,
                   sort_keys=True).encode()).hexdigest()


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def channel_state(state, username, posts):
    """מצב ערוץ: מזהי פוסטים שכבר עלו ושמות קבצים תפוסים.
    מעבר מהגרסה הישנה: אם הטביעה הישנה תואמת, הפוסטים הנוכחיים
    כבר עלו כ-000-014 ומסמנים אותם כעלו בלי להעלות שוב."""
    entry = state.get(username)
    if isinstance(entry, dict):
        return {"seen": list(entry.get("seen", [])),
                "names": list(entry.get("names", []))}
    if isinstance(entry, str) and entry == old_fingerprint(posts):
        return {"seen": [p["id"] for p in posts], "names": []}
    return {"seen": [], "names": []}


def main():
    if not yemot_upload.enabled():
        log("אין סיסמת קו, מדלג")
        return
    state = load_state()
    for ch in CHANNELS:
        try:
            posts = fetch_posts(ch["username"])
        except Exception as e:
            log(f"{ch['name']}: שגיאה בקריאת הערוץ {e}")
            continue
        entry = channel_state(state, ch["username"], posts)
        seen = set(entry["seen"])
        used_names = set(entry["names"])
        new_posts = [p for p in posts if p["id"] not in seen]
        if not new_posts:
            log(f"{ch['name']}: אין פוסטים חדשים, מדלג")
            state[ch["username"]] = entry
            save_state(state)
            continue
        log(f"{ch['name']}: {len(new_posts)} פוסטים חדשים")
        uploaded = 0
        for i, post in enumerate(new_posts):
            tmp = None
            try:
                tmp = make_audio(ch["name"], post)
                if tmp is None:
                    entry["seen"].append(post["id"])
                    continue
                name = file_name_for(post, i, used_names)
                yemot_upload._upload_one(tmp, ch["ext"], name)
                used_names.add(name)
                entry["names"].append(name)
                entry["seen"].append(post["id"])
                uploaded += 1
                log(f"{ch['name']}: פוסט {post['id']} עלה לשלוחה {ch['ext']} כקובץ {name}")
            except Exception as e:
                log(f"{ch['name']}: פוסט {post['id']} נכשל {e}")
            finally:
                if tmp and tmp.exists():
                    tmp.unlink()
            state[ch["username"]] = {
                "seen": entry["seen"][-MAX_SEEN:],
                "names": entry["names"][-MAX_SEEN:],
            }
            save_state(state)
        if uploaded:
            yemot_upload.announce_update(
                f"עלו פוסטים חדשים של {ch['name']} בשלוחה {ch['ext'].replace('/', ' ')}")
    log("סיום")


if __name__ == "__main__":
    main()
