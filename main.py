import os
import yt_dlp

print("Starting podcast download process...")

# יצירת תיקיית הפודקאסטים
os.makedirs("podcasts", exist_ok=True)

# רשימת המקורות להורדה
sources = [
    {
        'name': 'Gadi Taub',
        'url': 'https://www.youtube.com/@GadiTaub',
        'playlistend': 1 # מגביל לפרק האחרון לבדיקה
    },
    {
        'name': 'Tamir Dortel - Al HaMashmaut',
        'url': 'https://www.youtube.com/@AlHaMashmaut',
        'playlistend': 1
    },
    {
        'name': 'Tzemed Reim (NVP)',
        'url': 'https://www.youtube.com/@NVP_IL', # כתובת ערוץ NVP לדוגמה
        'matchtitle': 'צמד רעים', # מסנן רק סרטונים ששמם מכיל "צמד רעים"
        'playlistend': 1
    }
]

for source in sources:
    print(f"Downloading from: {source['name']}")
    
    ydl_opts = {
        'format': 'bestaudio/best',
        'outtmpl': 'podcasts/%(title)s.%(ext)s',
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
        'playlistend': source.get('playlistend', 1),
    }
    
    # הוספת סינון כותרת אם הוגדר (עבור צמד רעים)
    if 'matchtitle' in source:
        ydl_opts['matchtitle'] = source['matchtitle']

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([source['url']])
        print(f"Finished {source['name']} successfully!")
    except Exception as e:
        print(f"Error downloading {source['name']}: {e}")

print("All downloads process finished!")
