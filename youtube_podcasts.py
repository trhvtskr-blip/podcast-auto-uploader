import os,re,zipfile,smtplib,subprocess,json
from email.message import EmailMessage
OUTPUT_DIR="podcasts"
DOWNLOADED_FILE=os.path.join(OUTPUT_DIR,"downloaded_youtube.txt")
CHUNK_SECONDS=255;OVERLAP_SECONDS=1;BATCH_SIZE=5
YOUTUBE_FEEDS={"HaKabranit":"https://www.youtube.com/playlist?list=PLcv3NFnLaZVasCHfk6TUJ57_RM_BnlPHB"}
def sanitize_filename(n):
    c=re.sub(r'[\\/*?:"<>|]',"_",n);c=re.sub(r"\s+"," ",c).strip();return c[:100] or "episode"
def load_downloaded(p=DOWNLOADED_FILE):
    os.makedirs(OUTPUT_DIR,exist_ok=True)
    if not os.path.exists(p): return set()
    return {l.strip() for l in open(p,encoding="utf-8") if l.strip()}
def save_downloaded(e,p=DOWNLOADED_FILE):
    os.makedirs(OUTPUT_DIR,exist_ok=True)
    open(p,"a",encoding="utf-8").write(f"{e}\n")
def get_audio_duration(fp):
    r=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",fp],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    if r.returncode!=0: return 0.0
    try: return float(r.stdout.strip())
    except: return 0.0
def split_audio(inp,folder,pod,ep):
    os.makedirs(folder,exist_ok=True);dur=get_audio_duration(inp)
    if dur<=0: return []
    step=max(1,CHUNK_SECONDS-OVERLAP_SECONDS);chunks=[];start=0.0;num=1
    sp=sanitize_filename(pod);se=sanitize_filename(ep)
    while start<dur:
        out=os.path.join(folder,f"{sp} - {se} - part_{num:02d}.mp3")
        r=subprocess.run(["ffmpeg","-y","-ss",f"{start:.2f}","-t",f"{CHUNK_SECONDS:.2f}","-i",inp,"-c:a","libmp3lame","-b:a","128k",out],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        if r.returncode==0 and os.path.exists(out) and os.path.getsize(out)>0: chunks.append(out)
        start+=step;num+=1
    return chunks
def send_chunk_batch_as_zip(pod,ep,files,idx,total):
    user=os.environ.get("EMAIL_USER");pwd=os.environ.get("EMAIL_PASS");to=os.environ.get("EMAIL_TO") or user
    if not user or not pwd or not to: print("Missing email credentials");return False
    sp=sanitize_filename(pod);se=sanitize_filename(ep);zp=os.path.join(OUTPUT_DIR,f"{sp} - {se} - batch_{idx}_of_{total}.zip")
    try:
        with zipfile.ZipFile(zp,"w",zipfile.ZIP_DEFLATED) as zf:
            for f in files: zf.write(f,arcname=os.path.basename(f))
        msg=EmailMessage();msg["Subject"]=f"[{pod}] {ep} (Part {idx}/{total})";msg["From"]=user;msg["To"]=to;msg.set_content(f"Podcast: {pod}\nEpisode: {ep}\nBatch: {idx} of {total}")
        with open(zp,"rb") as f: msg.add_attachment(f.read(),maintype="application",subtype="zip",filename=os.path.basename(zp))
        with smtplib.SMTP(os.environ.get("SMTP_SERVER","smtp.gmail.com"),int(os.environ.get("SMTP_PORT","587"))) as s:
            s.starttls();s.login(user,pwd);s.send_message(msg)
        print(f"Sent batch {idx}/{total} for {pod} - {ep}");return True
    except Exception as e: print(f"Failed sending batch {idx}/{total}: {e}");return False
    finally:
        if os.path.exists(zp):
            try: os.remove(zp)
            except: pass
def cleanup_temp_files(audio,chunks,folder):
    for p in chunks:
        if os.path.exists(p):
            try: os.remove(p)
            except: pass
    try: os.rmdir(folder)
    except: pass
    if audio and os.path.exists(audio):
        try: os.remove(audio)
        except: pass
def process_youtube_feeds():
    os.makedirs(OUTPUT_DIR,exist_ok=True)
    if not os.path.exists(DOWNLOADED_FILE):
        open(DOWNLOADED_FILE,"w",encoding="utf-8").close()
    if not YOUTUBE_FEEDS: print("No YouTube feeds configured. Skipping YouTube step.");return
    downloaded=load_downloaded()
    for pod,url in YOUTUBE_FEEDS.items():
        print(f"--- Fetching YouTube playlist for: {pod} ---")
        try:
            r=subprocess.run(["yt-dlp","--flat-playlist","--playlist-reverse","--playlist-end","2","-J",url],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=60)
            if r.returncode!=0: print(f"[YouTube skipped/blocked] {pod}: {r.stderr.strip()[:500]}");continue
            entries=json.loads(r.stdout).get("entries") or []
            for entry in entries[:2]:
                vid=entry.get("id")
                if not vid: continue
                eid=f"yt:{vid}";title=entry.get("title") or f"YouTube_{vid}"
                if eid in downloaded: print(f"Already downloaded: {title}");continue
                print(f"Found new YouTube episode: {title}");safe=sanitize_filename(title);base=os.path.join(OUTPUT_DIR,f"{pod} - {safe}");exp=f"{base}.mp3";watch=entry.get("url") or f"https://www.youtube.com/watch?v={vid}";folder=os.path.join(OUTPUT_DIR,safe);chunks=[]
                try:
                    dl=subprocess.run(["yt-dlp","-x","--audio-format","mp3","--audio-quality","128K","-o",f"{base}.%(ext)s",watch],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=240)
                    if dl.returncode!=0 or not os.path.exists(exp): print(f"[YouTube download failed] {title}: {dl.stderr.strip()[:500]}");continue
                    chunks=split_audio(exp,folder,pod,title)
                    if chunks:
                        batches=[chunks[i:i+BATCH_SIZE] for i in range(0,len(chunks),BATCH_SIZE)];ok=True
                        for idx,b in enumerate(batches,1):
                            if not send_chunk_batch_as_zip(pod,title,b,idx,len(batches)): ok=False
                        if ok: save_downloaded(eid);downloaded.add(eid);print(f"Successfully processed YouTube: {title}")
                finally: cleanup_temp_files(exp,chunks,folder)
        except Exception as e: print(f"[YouTube error isolated] {pod}: {e}")
if __name__=="__main__": process_youtube_feeds()
