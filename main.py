import asyncio
import os
import re
import urllib.parse
from fastapi import FastAPI, HTTPException, Header, Query
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
import yt_dlp
import aiohttp

API_SECRET_KEY = os.environ.get("API_SECRET_KEY", "nexus_secret_key_123")

app = FastAPI(
    title="NexusMeta Downloader Engine",
    description="High-Speed Multi-Platform Video & Audio Extraction API",
    version="2.0.0",
)

def get_ydl_options(audio_only: bool = False) -> dict:
    fmt = (
        "bestaudio[protocol^=http][ext=m4a]/bestaudio[protocol^=http]/bestaudio/best"
        if audio_only
        else (
            "best[protocol^=http][ext=mp4][vcodec!=none][acodec!=none]/"
            "best[ext=mp4][vcodec!=none][acodec!=none]/"
            "best[protocol^=http]/best"
        )
    )
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "format": fmt,
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        },
        "extractor_args": {
            "youtube": {
                "player_client": ["android", "ios", "mweb"],
            }
        },
    }

async def extract_tiktok_direct(url: str) -> dict:
    """TikTok এর জন্য ওয়াটারমার্ক ছাড়া আল্ট্রা-ফাস্ট ডিরেক্ট এক্সট্র্যাক্টর"""
    clean_url = url.split("?")[0] if "?" in url else url
    api_url = f"https://www.tikwm.com/api/?url={urllib.parse.quote(clean_url, safe='')}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        try:
            async with session.get(api_url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data and data.get("code") == 0 and data.get("data"):
                        d = data["data"]
                        return {
                            "title": d.get("title", "TikTok Video"),
                            "uploader": d.get("author", {}).get("nickname", "TikTok Creator"),
                            "duration": d.get("duration", 0),
                            "thumbnail": d.get("cover", ""),
                            "video_url": d.get("hdplay") or d.get("play", ""),
                            "audio_url": d.get("music", ""),
                            "platform": "tiktok",
                            "images": d.get("images") or [],
                        }
        except Exception:
            pass
    return None

def extract_with_ytdlp(url: str, audio_only: bool = False) -> dict:
    opts = get_ydl_options(audio_only)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            return None
        if "entries" in info and info["entries"]:
            info = info["entries"][0]

        formats = info.get("formats") or []
        direct_url = ""
        
        # ডিরেক্ট স্ট্রিমিং লিঙ্ক নির্বাচন
        for f in reversed(formats):
            u = f.get("url", "")
            protocol = str(f.get("protocol", ""))
            if u and protocol.startswith("http") and ".m3u8" not in u.lower():
                if audio_only and f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none"):
                    direct_url = u
                    break
                elif not audio_only and f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none"):
                    direct_url = u
                    break
        
        if not direct_url:
            direct_url = info.get("url", "")

        return {
            "title": info.get("title", "Extracted Video"),
            "uploader": info.get("uploader") or info.get("channel") or "Creator",
            "duration": info.get("duration", 0),
            "thumbnail": info.get("thumbnail", ""),
            "download_url": direct_url,
            "platform": info.get("extractor_key", "generic").lower(),
            "http_headers": info.get("http_headers") or {},
        }

@app.get("/")
def home():
    return {
        "status": "online",
        "service": "NexusMeta Video Downloader API",
        "docs": "/docs",
    }

@app.get("/api/extract")
async def extract_media(
    url: str = Query(..., description="The social video URL (YT, TikTok, FB, IG, etc.)"),
    audio: bool = Query(False, description="Extract MP3 audio only"),
    x_api_key: str = Header(None, alias="X-API-Key"),
):
    if API_SECRET_KEY and x_api_key != API_SECRET_KEY:
        raise HTTPException(status_code=403, detail="Invalid API Secret Key")

    url = url.strip()
    if not url.startswith("http"):
        raise HTTPException(status_code=400, detail="Invalid URL format")

    # ১. টিকটক চেক
    if "tiktok.com" in url.lower():
        tiktok_res = await extract_tiktok_direct(url)
        if tiktok_res:
            target_link = tiktok_res["audio_url"] if audio else tiktok_res["video_url"]
            return {
                "success": True,
                "title": tiktok_res["title"],
                "author": tiktok_res["uploader"],
                "duration": tiktok_res["duration"],
                "thumbnail": tiktok_res["thumbnail"],
                "download_url": target_link,
                "platform": "tiktok",
                "images": tiktok_res.get("images", []),
            }

    # ২. অন্যান্য সব প্ল্যাটফর্ম (YouTube, FB, IG, Twitter, Reddit)
    try:
        data = await asyncio.to_thread(extract_with_ytdlp, url, audio)
        if not data or not data.get("download_url"):
            raise HTTPException(status_code=404, detail="Could not extract video stream")

        return {
            "success": True,
            "title": data["title"],
            "author": data["uploader"],
            "duration": data["duration"],
            "thumbnail": data["thumbnail"],
            "download_url": data["download_url"],
            "platform": data["platform"],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Extraction failed: {str(e)}")

@app.get("/api/download")
async def download_redirect(
    url: str = Query(..., description="Video URL"),
    audio: bool = Query(False),
    x_api_key: str = Header(None, alias="X-API-Key"),
):
    res = await extract_media(url=url, audio=audio, x_api_key=x_api_key)
    download_link = res.get("download_url")
    if not download_link:
        raise HTTPException(status_code=404, detail="Stream URL not found")
    return RedirectResponse(url=download_link, status_code=307)
