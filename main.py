import asyncio
import html
import json
import os
import re

import aiohttp
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SYNVA_API = os.getenv("SYNVA_API", "").strip().rstrip("/")
ACCESS_SYNVA_API = os.getenv("ACCESS_SYNVA_API", "").strip()
MAX_UPLOAD_BYTES = 49 * 1024 * 1024
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def detect_route(url: str) -> tuple:
    low = url.lower()
    if "tiktok.com" in low or "vm.tiktok.com" in low or "vt.tiktok.com" in low:
        return "tiktok", "/synva-ttk"
    if "instagram.com" in low or "instagr.am" in low:
        return "instagram", "/synva-ins"
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube", "/synva-yt"
    if "facebook.com" in low or "fb.watch" in low or "fb.com" in low:
        return "facebook", "/synva-fb"
    if "twitter.com" in low or "x.com" in low:
        return "twitter", "/synva-tiwtor"
    return "", ""


async def tg_call(session: aiohttp.ClientSession, method: str, payload: dict = None, form_data=None) -> dict:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    try:
        if form_data is not None:
            async with session.post(url, data=form_data, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                return await resp.json(content_type=None)
        async with session.post(url, json=payload or {}, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            return await resp.json(content_type=None)
    except Exception as exc:
        return {"ok": False, "description": str(exc)}


async def send_msg(session, chat_id: int, text: str, reply_to: int = None, buttons: list = None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    return await tg_call(session, "sendMessage", payload)


async def edit_msg(session, chat_id: int, msg_id: int, text: str):
    await tg_call(
        session,
        "editMessageText",
        {"chat_id": chat_id, "message_id": msg_id, "text": text, "parse_mode": "HTML"},
    )


async def del_msg(session, chat_id: int, msg_id: int):
    if msg_id:
        await tg_call(session, "deleteMessage", {"chat_id": chat_id, "message_id": msg_id})


async def fetch_bytes(session: aiohttp.ClientSession, url: str, custom_headers: dict = None) -> tuple:
    hdrs = {"User-Agent": DEFAULT_UA}
    if isinstance(custom_headers, dict):
        hdrs.update(custom_headers)
    try:
        async with session.get(url, headers=hdrs, timeout=aiohttp.ClientTimeout(total=90)) as resp:
            if resp.status not in (200, 206):
                return None, False, 0.0, f"HTTP {resp.status}"
            clen = int(resp.headers.get("Content-Length") or 0)
            if clen > MAX_UPLOAD_BYTES:
                return None, True, clen / (1024 * 1024), ""
            chunks = []
            total = 0
            async for chunk in resp.content.iter_chunked(65536):
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    return None, True, total / (1024 * 1024), ""
                chunks.append(chunk)
            return b"".join(chunks), False, total / (1024 * 1024), ""
    except Exception as exc:
        return None, False, 0.0, str(exc)[:100]


async def process_link(session: aiohttp.ClientSession, msg: dict):
    chat_id = msg["chat"]["id"]
    msg_id = msg["message_id"]
    text = (msg.get("text") or msg.get("caption") or "").strip()

    if text.startswith("/start"):
        await send_msg(
            session,
            chat_id,
            "<b>Synva API Test Bot Online</b>\n\nSend any TikTok, Instagram, YouTube, Facebook, or X link to test auto-download.\nUse <code>/audio &lt;link&gt;</code> for audio mode.",
            reply_to=msg_id,
        )
        return

    audio_only = text.lower().startswith(("/audio", "/mp3"))
    urls = re.findall(r"https?://[^\s]+", text)
    if not urls:
        return

    target_url = next((u for u in urls if "tiktoklite" not in u), urls[0]).rstrip(".,)>]\"'")
    platform, route = detect_route(target_url)
    if not route:
        return

    if not SYNVA_API or not ACCESS_SYNVA_API:
        await send_msg(session, chat_id, "<b>Error:</b> <code>SYNVA_API</code> or <code>ACCESS_SYNVA_API</code> missing in .env", reply_to=msg_id)
        return

    status_res = await send_msg(
        session,
        chat_id,
        f"<code>⏳</code> Fetching <b>{platform.title()}</b> via Synva API...",
        reply_to=msg_id,
    )
    status_id = status_res["result"]["message_id"] if status_res.get("ok") else None

    await tg_call(session, "sendChatAction", {"chat_id": chat_id, "action": "upload_voice" if audio_only else "upload_video"})

    try:
        async with session.get(
            f"{SYNVA_API}{route}",
            params={"url": target_url, "audio": str(audio_only).lower()},
            headers={"x-api-pass": ACCESS_SYNVA_API},
            timeout=aiohttp.ClientTimeout(total=180),
        ) as resp:
            api_data = await resp.json(content_type=None)
            http_code = resp.status
    except Exception as exc:
        await del_msg(session, chat_id, status_id)
        await send_msg(
            session,
            chat_id,
            f"<b>Gateway Connection Failed</b>\n<code>{html.escape(str(exc)[:180])}</code>",
            reply_to=msg_id,
        )
        return

    if http_code != 200 or not isinstance(api_data, dict) or not api_data.get("ok"):
        await del_msg(session, chat_id, status_id)
        detail = api_data.get("detail") if isinstance(api_data, dict) and "detail" in api_data else api_data
        errs = detail.get("errors") if isinstance(detail, dict) else [str(detail)]
        err_lines = "\n".join(f"• <code>{html.escape(str(e)[:160])}</code>" for e in (errs or [f"HTTP {http_code}"]))
        await send_msg(
            session,
            chat_id,
            f"<b>{platform.title()} API Error (HTTP {http_code})</b>\n{err_lines}",
            reply_to=msg_id,
        )
        return

    title = api_data.get("title") or "Media"
    author = api_data.get("author") or "Creator"
    duration = api_data.get("duration") or "N/A"
    quality = api_data.get("quality") or "HD"
    engine = api_data.get("engine") or "Synva"
    items = api_data.get("items") or []

    if not items:
        await del_msg(session, chat_id, status_id)
        await send_msg(session, chat_id, "<b>API returned 0 media items.</b>", reply_to=msg_id)
        return

    dur_link = f'<a href="{html.escape(target_url, quote=True)}">{html.escape(duration)}</a>'
    if len(items) > 1 and not audio_only:
        if status_id:
            await edit_msg(session, chat_id, status_id, f"<code>⏳</code> Downloading {len(items)} album items...")
        sem = asyncio.Semaphore(5)

        async def dl_one(idx, it):
            async with sem:
                b, _, _, e = await fetch_bytes(session, it["url"], it.get("headers"))
                return idx, it.get("type", "photo"), b, e

        results = await asyncio.gather(*(dl_one(i, it) for i, it in enumerate(items[:10])))
        valid = [r for r in results if r[2]]
        if not valid:
            await del_msg(session, chat_id, status_id)
            await send_msg(session, chat_id, "<b>Album download failed from CDN URLs.</b>", reply_to=msg_id)
            return

        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        form.add_field("reply_parameters", json.dumps({"message_id": msg_id}))
        caption = (
            f"<b>{html.escape(title[:140])}</b>\n"
            f"Creator: <code>{html.escape(author)}</code>\n"
            f"Engine: <code>{html.escape(engine)}</code> • Items: <code>{len(valid)}</code>"
        )
        media_list = []
        for pos, (_, mtype, mbytes, _) in enumerate(valid):
            ext = "mp4" if mtype == "video" else "jpg"
            fname = f"file_{pos}"
            form.add_field(fname, mbytes, filename=f"item_{pos}.{ext}")
            entry = {"type": mtype, "media": f"attach://{fname}"}
            if pos == 0:
                entry["caption"] = caption
                entry["parse_mode"] = "HTML"
            media_list.append(entry)
        form.add_field("media", json.dumps(media_list))
        res = await tg_call(session, "sendMediaGroup", form_data=form)
        await del_msg(session, chat_id, status_id)
        if not res.get("ok"):
            await send_msg(session, chat_id, f"<b>Telegram Error:</b> <code>{html.escape(res.get('description', 'Failed'))}</code>", reply_to=msg_id)
        return

    first = items[0]
    media_url = first.get("url", "")
    if status_id:
        await edit_msg(session, chat_id, status_id, "<code>⏳</code> Downloading media stream...")

    raw_bytes, oversized, size_mb, dl_err = await fetch_bytes(session, media_url, first.get("headers"))
    if oversized:
        await del_msg(session, chat_id, status_id)
        await send_msg(
            session,
            chat_id,
            f"<b>{html.escape(title[:140])}</b>\nCreator: <code>{html.escape(author)}</code>\nDuration: {dur_link}\nSize: <code>{size_mb:.1f} MB</code> (Over 50 MB Telegram limit)",
            reply_to=msg_id,
            buttons=[[{"text": "Download Direct", "url": media_url}]],
        )
        return

    if not raw_bytes:
        await del_msg(session, chat_id, status_id)
        await send_msg(
            session,
            chat_id,
            f"<b>CDN Download Failed</b>\n<code>{html.escape(dl_err or 'Empty data')}</code>",
            reply_to=msg_id,
            buttons=[[{"text": "Try Direct Link", "url": media_url}]],
        )
        return

    if status_id:
        await edit_msg(session, chat_id, status_id, "<code>⏳</code> Uploading to Telegram...")

    caption = (
        f"<b>{html.escape(title[:150])}</b>\n\n"
        f"👤 <b>Creator:</b> <code>{html.escape(author)}</code>\n"
        f"⏱️ <b>Duration:</b> {dur_link}\n"
        f"🎞️ <b>Quality:</b> <code>{html.escape(quality)}</code>\n"
        f"📦 <b>Size:</b> <code>{size_mb:.2f} MB</code>\n"
        f"⚙️ <b>Engine:</b> <code>{html.escape(engine)}</code>"
    )
    is_aud = audio_only or first.get("type") == "audio"
    form = aiohttp.FormData()
    form.add_field("chat_id", str(chat_id))
    if is_aud:
        form.add_field("audio", raw_bytes, filename="audio.mp3", content_type="audio/mpeg")
        form.add_field("title", title[:64])
        form.add_field("performer", author[:64])
        tg_method = "sendAudio"
    elif first.get("type") == "photo":
        form.add_field("photo", raw_bytes, filename="photo.jpg", content_type="image/jpeg")
        tg_method = "sendPhoto"
    else:
        form.add_field("video", raw_bytes, filename="video.mp4", content_type="video/mp4")
        form.add_field("supports_streaming", "true")
        tg_method = "sendVideo"

    form.add_field("caption", caption)
    form.add_field("parse_mode", "HTML")
    form.add_field("reply_parameters", json.dumps({"message_id": msg_id}))
    form.add_field("reply_markup", json.dumps({"inline_keyboard": [[{"text": "Original Link", "url": target_url}]]}))

    up_res = await tg_call(session, tg_method, form_data=form)
    await del_msg(session, chat_id, status_id)
    if not up_res.get("ok"):
        await send_msg(session, chat_id, f"<b>Telegram Upload Failed:</b> <code>{html.escape(up_res.get('description', 'Error'))}</code>", reply_to=msg_id)


async def main():
    if not BOT_TOKEN:
        print("BOT_TOKEN missing in .env")
        return
    connector = aiohttp.TCPConnector(limit=50)
    async with aiohttp.ClientSession(connector=connector) as session:
        offset = 0
        print("Test Bot Running...")
        while True:
            try:
                async with session.get(
                    f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                    params={"offset": offset, "timeout": 25},
                    timeout=aiohttp.ClientTimeout(total=35),
                ) as resp:
                    data = await resp.json(content_type=None)
                if data.get("ok"):
                    for upd in data.get("result", []):
                        offset = upd["update_id"] + 1
                        msg = upd.get("message")
                        if msg and (msg.get("text") or msg.get("caption")):
                            asyncio.create_task(process_link(session, msg))
            except Exception:
                await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main())
