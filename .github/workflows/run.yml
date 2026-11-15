import os
import yt_dlp

# רשימת הערוצים המעודכנת והמדויקת
CHANNELS = [
    "https://www.youtube.com/@GadiTaubOfficial",  # הערוץ הרשמי של גדי טאוב
    "https://www.youtube.com/@AlHaMashmaut",       # תמיר דורטל - על המשמעות
    "https://www.youtube.com/@NVP_Israel",         # צמד רעים / NVP
]

OUTPUT_DIR = "podcasts"

def download_podcasts():
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)

    ydl_opts = {
        'format': 'bestaudio/best',
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '128',
        }],
        'outtmpl': os.path.join(OUTPUT_DIR, '%(uploader)s - %(title)s.%(ext)s'),
        'download_archive': os.path.join(OUTPUT_DIR, 'downloaded.txt'),
        'playlistend': 2,
        'ignoreerrors': True,
        # הגדרות עקיפה לזיהוי בוטים של יוטיוב
        'extractor_args': {'youtube': {'player_client': ['android', 'web']}},
    }

    for channel in CHANNELS:
        print(f"Downloading from: {channel}")
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([channel])
        except Exception as e:
            print(f"Error downloading {channel}: {e}")

if __name__ == "__main__":
    print("Starting podcast download process...")
    download_podcasts()
