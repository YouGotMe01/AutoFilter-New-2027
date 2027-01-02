import asyncio
import logging
import mimetypes
import secrets
from aiohttp import web
from info import MAX_CONCURRENT_STREAMS, STREAM_WAIT_TIMEOUT
from utils import temp
from web.utils.custom_dl import tg_custom_yield, get_cached_file_properties, chunk_size, offset_fix
from web.utils.render_template import render_page

routes = web.RouteTableDef()
_warm_tasks = set()
_stream_semaphore = None


def _get_stream_semaphore() -> asyncio.Semaphore:
    global _stream_semaphore
    if _stream_semaphore is None:
        _stream_semaphore = asyncio.Semaphore(max(1, MAX_CONCURRENT_STREAMS))
    return _stream_semaphore

home_template = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="theme-color" content="#090b10">
    <title>Isaimini Prime Bot</title>
    <style>
        *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
            background: #090b10;
            color: #f1f5f9;
            min-height: 100vh;
            display: grid;
            place-items: center;
            padding: 20px 14px;
            -webkit-font-smoothing: antialiased;
        }
        .card {
            width: 100%;
            max-width: 440px;
            background: #111521;
            border: 1px solid #232b42;
            border-radius: 16px;
            padding: 28px 22px;
            text-align: center;
        }
        .thumb {
            width: 120px;
            height: 120px;
            object-fit: cover;
            border-radius: 20px;
            border: 1px solid #232b42;
            margin-bottom: 16px;
        }
        h1 {
            font-size: clamp(28px, 6vw, 40px);
            font-weight: 800;
            margin-bottom: 10px;
            line-height: 1.1;
            background: linear-gradient(90deg, #38bdf8, #f472b6, #fb923c);
            -webkit-background-clip: text;
            background-clip: text;
            color: transparent;
        }
        p { font-size: 14px; color: #94a3b8; margin-bottom: 20px; line-height: 1.45; }
        .cta {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 100%;
            padding: 12px 16px;
            border-radius: 11px;
            background: #38bdf8;
            color: #06131f;
            font-size: 14px;
            font-weight: 750;
            text-decoration: none;
            transition: filter 0.15s ease, transform 0.1s ease;
        }
        .cta:hover { filter: brightness(1.08); }
        .cta:active { transform: scale(0.98); }
        .status {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            margin-top: 16px;
            font-size: 12px;
            color: #22c55e;
            font-weight: 600;
        }
        .dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #22c55e;
        }
    </style>
</head>
<body>
    <main class="card">
        <img src="https://graph.org/file/a27f4c86131d3278b3dc8.jpg" alt="Isaimini Prime" class="thumb" loading="lazy">
        <h1>Isaimini Prime</h1>
        <p>Fast Telegram file streaming &amp; direct downloads with VLC, MX Player, and Playit support.</p>
        <a class="cta" href="https://telegram.me/isaimini_updates" target="_blank" rel="noopener">Open Telegram Channel</a>
        <div class="status"><span class="dot" aria-hidden="true"></span>Server Online</div>
    </main>
</body>
</html>
"""


@routes.get("/", allow_head=True)
async def root_route_handler(request):
    return web.Response(
        text=home_template,
        content_type='text/html',
        headers={"Cache-Control": "public, max-age=300"},
    )


@routes.get("/health", allow_head=True)
async def health_handler(request):
    return web.Response(text="ok", content_type="text/plain", headers={"Cache-Control": "no-store"})


@routes.get("/favicon.ico")
async def favicon_handler(request):
    return web.Response(status=204, headers={"Cache-Control": "public, max-age=86400"})


@routes.get(r"/watch/{message_id:\d+}")
async def stream_handler(request):
    try:
        message_id = int(request.match_info['message_id'])
        user_agent = request.headers.get("User-Agent", "")
        html = await render_page(message_id, user_agent=user_agent)

        async def _warm_session():
            try:
                media_msg, file_props = await get_cached_file_properties(message_id)
                await tg_custom_yield.generate_media_session(temp.BOT, media_msg, data=file_props)
            except Exception:
                pass

        task = asyncio.create_task(_warm_session())
        _warm_tasks.add(task)
        task.add_done_callback(_warm_tasks.discard)
        return web.Response(
            text=html,
            content_type='text/html',
            headers={"Cache-Control": "public, max-age=300", "Vary": "User-Agent"},
        )
    except ValueError as e:
        logging.error(e)
        raise web.HTTPNotFound


@routes.get(r"/download/{message_id:\d+}", allow_head=True)
async def download_stream_handler(request):
    try:
        message_id = int(request.match_info['message_id'])
        return await media_streamer(request, message_id, disposition="attachment")
    except ValueError as e:
        logging.error(e)
        raise web.HTTPNotFound


@routes.get(r"/{message_id:\d+}", allow_head=True)
async def old_stream_handler(request):
    try:
        message_id = int(request.match_info['message_id'])
        return await media_streamer(request, message_id, disposition="inline")
    except ValueError as e:
        logging.error(e)
        raise web.HTTPNotFound


async def media_streamer(request, message_id: int, disposition: str = "inline"):
    range_header = request.headers.get('Range')
    media_msg, file_properties = await get_cached_file_properties(message_id)
    file_size = file_properties.file_size
    etag = f'"{message_id}-{file_size}"'

    if not range_header and request.headers.get('If-None-Match') == etag:
        return web.Response(
            status=304,
            headers={"ETag": etag, "Cache-Control": "private, max-age=3600"},
        )

    if range_header:
        raw_range = range_header.strip().replace('bytes=', '', 1)
        start_str, end_str = raw_range.split('-', 1)
        if not start_str and end_str:
            suffix = int(end_str)
            from_bytes = max(file_size - suffix, 0)
            until_bytes = file_size - 1
        else:
            from_bytes = int(start_str)
            until_bytes = int(end_str) if end_str else file_size - 1
    else:
        from_bytes = request.http_range.start or 0
        until_bytes = (request.http_range.stop - 1) if request.http_range.stop is not None else file_size - 1

    if until_bytes >= file_size:
        until_bytes = file_size - 1
    if from_bytes < 0 or from_bytes > until_bytes or from_bytes >= file_size:
        raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{file_size}"})

    req_length = until_bytes - from_bytes + 1

    file_name = file_properties.file_name if file_properties.file_name \
        else f"{secrets.token_hex(2)}.jpeg"
    safe_header_name = file_name.replace("\r", " ").replace("\n", " ").replace('"', "'")
    guessed_mime = mimetypes.guess_type(file_name)[0]
    mime_type = file_properties.mime_type if file_properties.mime_type \
        else (guessed_mime or "application/octet-stream")

    headers = {
        "Content-Type": mime_type,
        "Content-Disposition": f'{disposition}; filename="{safe_header_name}"',
        "Accept-Ranges": "bytes",
        "Content-Length": str(req_length),
        "ETag": etag,
        "Cache-Control": "private, max-age=3600",
        "X-Accel-Buffering": "no",
    }
    if range_header:
        headers["Content-Range"] = f"bytes {from_bytes}-{until_bytes}/{file_size}"

    status = 206 if range_header else 200
    if request.method == "HEAD":
        return web.Response(status=status, headers=headers)

    sem = _get_stream_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=max(0.1, STREAM_WAIT_TIMEOUT))
    except asyncio.TimeoutError:
        return web.Response(
            status=503,
            text="Server is busy streaming to other viewers. Please retry in a few seconds.",
            headers={"Retry-After": "5", "Cache-Control": "no-store"},
        )

    try:
        new_chunk_size = await chunk_size(req_length)
        offset = await offset_fix(from_bytes, new_chunk_size)
        first_part_cut = from_bytes - offset
        last_part_cut = (until_bytes % new_chunk_size) + 1
        part_count = (until_bytes // new_chunk_size) - (offset // new_chunk_size) + 1
        body = tg_custom_yield.yield_file(
            media_msg,
            offset,
            first_part_cut,
            last_part_cut,
            part_count,
            new_chunk_size,
            data=file_properties,
            message_id=message_id,
        )

        resp = web.StreamResponse(status=status, headers=headers)
        try:
            await resp.prepare(request)
            async for chunk in body:
                if request.transport is None or request.transport.is_closing():
                    break
                await resp.write(chunk)
            else:
                if request.transport is not None and not request.transport.is_closing():
                    await resp.write_eof()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            await body.aclose()
        return resp
    finally:
        sem.release()
