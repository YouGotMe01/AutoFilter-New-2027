import html as html_lib
import mimetypes
import secrets
import urllib.parse
import aiofiles
from info import URL
from utils import get_size
from web.utils.custom_dl import get_cached_file_properties

_template_cache = {}
_AUDIO_FORMATS = frozenset(('audio/mpeg', 'audio/mp4', 'audio/x-mpegurl', 'audio/vnd.wav'))
_VIDEO_FORMATS = frozenset(('video/mp4', 'video/avi', 'video/ogg', 'video/h264', 'video/h265', 'video/x-matroska'))


async def _load_template(path: str) -> str:
    cached = _template_cache.get(path)
    if cached is not None:
        return cached
    async with aiofiles.open(path, 'r', encoding='utf-8') as f:
        content = await f.read()
    _template_cache[path] = content
    return content


async def fetch_properties(message_id):
    _, file_properties = await get_cached_file_properties(message_id)
    file_name = file_properties.file_name if file_properties.file_name \
        else f"{secrets.token_hex(2)}.jpeg"
    guessed_mime = mimetypes.guess_type(file_name)[0]
    mime_type = file_properties.mime_type if file_properties.mime_type \
        else (guessed_mime or "application/octet-stream")
    return file_name, mime_type, file_properties.file_size


async def render_page(message_id):
    file_name, mime_type, file_size_bytes = await fetch_properties(message_id)
    safe_name = html_lib.escape(file_name, quote=True)
    src = urllib.parse.urljoin(URL, str(message_id))
    safe_src = html_lib.escape(src, quote=True)
    mime_lower = mime_type.lower()
    if mime_lower in _VIDEO_FORMATS:
        template = await _load_template('web/template/req.html')
        heading = html_lib.escape(f'Watch {file_name}', quote=True)
        tag = mime_type.split('/')[0].strip()
        html = template.replace('tag', tag) % (heading, safe_name, safe_src)
    elif mime_lower in _AUDIO_FORMATS:
        template = await _load_template('web/template/req.html')
        heading = html_lib.escape(f'Listen {file_name}', quote=True)
        tag = mime_type.split('/')[0].strip()
        html = template.replace('tag', tag) % (heading, safe_name, safe_src)
    else:
        template = await _load_template('web/template/dl.html')
        heading = html_lib.escape(f'Download {file_name}', quote=True)
        file_size = get_size(file_size_bytes or 0)
        html = template % (heading, safe_name, safe_src, file_size)
    current_url = html_lib.escape(f'{URL}{str(message_id)}', quote=True)
    html_code = f'''
   <p>
    <center><h3>Click on 👇 button to watch in your favorite player or to Download</h3></center>
    <center>
        <button style="font-size: 20px; background-color: skyblue; border-radius: 10px;" onclick="window.location.href = 'intent:{current_url}#Intent;package=com.mxtech.videoplayer.ad;S.title={safe_name};end'">MX player</button> &nbsp
        <button style="font-size: 20px; background-color: orange; border-radius: 10px;" onclick="window.location.href = 'vlc://{current_url}'">VLC player</button> &nbsp <br>
        <p>&nbsp</p>
        <button style="font-size: 20px; background-color: red; border-radius: 10px;" onclick="window.location.href = 'playit://playerv2/video?url={current_url}&amp;title={safe_name}'">Playit player</button> &nbsp <br>
        <p>&nbsp</p>
        <button style="font-size: 20px; background-color: yellow; border-radius: 10px;" onclick="window.location.href = '{current_url}'">Download and Watch</button> &nbsp
    </center>
</p>
</p>
<center>
    <h2>
        <a href="https://telegram.me/isaimini_updates">
            <img src="https://graph.org/file/b57cdba982191a25db535.jpg" alt="isaimini" width="150" height="75">
        </a>
    </h2>
</center>

'''

    html += html_code
    return html
