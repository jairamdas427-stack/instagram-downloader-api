import os, re, tempfile, subprocess, shutil
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
import yt_dlp

app = FastAPI(title="Instagram Downloader API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

IG_RE = re.compile(r"^https?://(www\.)?instagram\.com/(reel|reels|p|tv)/[A-Za-z0-9_-]+/?(\?.*)?$")

class FetchReq(BaseModel):
    url: str

def clean_url(url: str) -> str:
    url = url.strip().split("?")[0]
    if not IG_RE.match(url):
        raise HTTPException(400, "Please paste a public Instagram video, Reel or post link.")
    return url

def extract(url: str):
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "nocheckcertificate": os.environ.get("YTDLP_NO_CHECK_CERT") == "1"}
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)

@app.get("/")
def health():
    return {"ok": True, "service": "instagram-downloader"}

@app.post("/api/fetch")
def fetch(req: FetchReq):
    url = clean_url(req.url)
    try:
        info = extract(url)
    except Exception as e:
        raise HTTPException(502, "Could not fetch this video. It may be private, deleted, or Instagram blocked the request. Try again in a minute.")
    if info.get("_type") == "playlist" and info.get("entries"):
        info = info["entries"][0]
    formats = []
    seen = set()
    for f in info.get("formats") or []:
        if f.get("vcodec") in (None, "none"):
            continue
        h = f.get("height"); w = f.get("width")
        label = f"{min(w,h)}p" if (w and h) else "Original"
        key = (w, h, round((f.get("tbr") or 0)))
        if key in seen:
            continue
        seen.add(key)
        formats.append({
            "format_id": f["format_id"],
            "label": label,
            "width": w, "height": h,
            "ext": f.get("ext") or "mp4",
            "tbr": f.get("tbr"),
            "filesize": f.get("filesize") or f.get("filesize_approx"),
            "has_audio": f.get("acodec") not in (None, "none"),
            "vcodec": f.get("vcodec"),
        })
    # Best first: height, then bitrate
    formats.sort(key=lambda x: ((x["height"] or 0), (x["tbr"] or 0)), reverse=True)
    # Keep one (best bitrate) per height, plus keep extra bitrates labelled
    if not formats:
        raise HTTPException(404, "No downloadable video found in this link (it may be a photo post).")
    return {
        "id": info.get("id"),
        "title": info.get("title") or "Instagram video",
        "uploader": info.get("uploader"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "url": url,
        "formats": formats,
    }

@app.get("/api/download")
def download(url: str = Query(...), format_id: str = Query(...)):
    url = clean_url(url)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", format_id):
        raise HTTPException(400, "Bad quality option.")
    tmp = tempfile.mkdtemp(prefix="igdl-")
    out = os.path.join(tmp, "video.%(ext)s")
    # Merge chosen video with best audio, copy streams (no re-encode = original quality)
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "format": f"{format_id}+bestaudio/{format_id}/best",
        "outtmpl": out,
        "merge_output_format": "mp4",
        "nocheckcertificate": os.environ.get("YTDLP_NO_CHECK_CERT") == "1",
        "postprocessors": [{"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}],
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(502, "Download failed. Instagram may have blocked it; try again in a minute.")
    files = [os.path.join(tmp, f) for f in os.listdir(tmp)]
    if not files:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(502, "Download failed, no file produced.")
    path = max(files, key=os.path.getsize)
    name = f"instagram-{info.get('id','video')}.mp4"
    return FileResponse(path, media_type="video/mp4", filename=name)
