import asyncio
import time
import math
import logging
import secrets
import mimetypes
from info import BIN_CHANNEL
from utils import temp
from aiohttp import web
from web.utils.custom_dl import tg_custom_yield, get_cached_file_properties, chunk_size, offset_fix
from web.utils.render_template import render_page
from urllib.parse import quote_plus

routes = web.RouteTableDef()
_warm_tasks = set()

# From chatGPT
home_template = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Isaimini Prime Bot</title>
    <style>
        /* Add your CSS styles for the chatbot title and image here */
        /* Example styles for the title */
        .chatbot-title {
            text-align: center;
            font-size: 24px;
            margin-top: 20px;
        }

        /* Example styles for the image */
        .chatbot-image {
            display: block;
            margin: 0 auto;
            max-width: 300px;
        }
    </style>
</head>
<body>
    <!-- Image above the chatbot title -->
    <img src="https://graph.org/file/a27f4c86131d3278b3dc8.jpg" alt="Thumb Image" class="chatbot-image">

    <!-- Chatbot title -->
    <h1 class="chatbot-title"><a href=https://telegram.me/isaimini_updates>❤️ 𝗜𝘀𝗮𝗶𝗺𝗶𝗻𝗶 𝗣𝗿𝗶𝗺𝗲 ❤️</a></h1>
</body>
</html>
"""

@routes.get("/", allow_head=True)
async def root_route_handler(request):
    return web.Response(text=home_template, content_type='text/html')


@routes.get("/favicon.ico")
async def favicon_handler(request):
    return web.Response(status=204)


@routes.get(r"/watch/{message_id:\d+}")
async def stream_handler(request):
    try:
        message_id = int(request.match_info['message_id'])
        html = await render_page(message_id)
        # Pre-warm the DC media session while the browser parses HTML / Plyr JS
        async def _warm_session():
            try:
                media_msg, file_props = await get_cached_file_properties(message_id)
                await tg_custom_yield.generate_media_session(temp.BOT, media_msg, data=file_props)
            except Exception:
                pass
        task = asyncio.create_task(_warm_session())
        _warm_tasks.add(task)
        task.add_done_callback(_warm_tasks.discard)
        return web.Response(text=html, content_type='text/html')
    except ValueError as e:
        logging.error(e)
        raise web.HTTPNotFound


@routes.get(r"/download/{message_id:\d+}")
@routes.get(r"/{message_id:\d+}")
async def old_stream_handler(request):
    try:
        message_id = int(request.match_info['message_id'])
        return await media_streamer(request, message_id)
    except ValueError as e:
        logging.error(e)
        raise web.HTTPNotFound
        

async def media_streamer(request, message_id: int):
    range_header = request.headers.get('Range')
    media_msg, file_properties = await get_cached_file_properties(message_id)
    file_size = file_properties.file_size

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

    file_name = file_properties.file_name if file_properties.file_name \
        else f"{secrets.token_hex(2)}.jpeg"
    guessed_mime = mimetypes.guess_type(file_name)[0]
    mime_type = file_properties.mime_type if file_properties.mime_type \
        else (guessed_mime or "application/octet-stream")

    headers = {
        "Content-Type": mime_type,
        "Content-Disposition": f'attachment; filename="{file_name}"',
        "Accept-Ranges": "bytes",
        "Content-Length": str(req_length),
        "X-Accel-Buffering": "no",
    }
    if range_header:
        headers["Content-Range"] = f"bytes {from_bytes}-{until_bytes}/{file_size}"

    return web.Response(
        status=206 if range_header else 200,
        body=body,
        headers=headers,
    )
