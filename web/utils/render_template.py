import html as html_lib
import json
import mimetypes
import secrets
import urllib.parse
import aiofiles
from cache_utils import TTLCache
from info import URL
from utils import get_size
from web.utils.custom_dl import get_cached_file_properties

_template_cache = {}
_page_cache = TTLCache(maxsize=256, ttl=600)
_AUDIO_FORMATS = frozenset(('audio/mpeg', 'audio/mp4', 'audio/x-mpegurl', 'audio/vnd.wav', 'audio/ogg', 'audio/flac', 'audio/aac', 'audio/webm'))
_VIDEO_FORMATS = frozenset(('video/mp4', 'video/avi', 'video/ogg', 'video/h264', 'video/h265', 'video/x-matroska', 'video/webm', 'video/quicktime'))


async def _load_template(path: str) -> str:
    cached = _template_cache.get(path)
    if cached is not None:
        return cached
    async with aiofiles.open(path, 'r', encoding='utf-8') as f:
        content = await f.read()
    _template_cache[path] = content
    return content


def _js_json(value: str) -> str:
    """Safely serialize string for inline <script> without allowing </script> breakout."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _build_player_urls(stream_url: str, file_name: str, media_kind: str):
    parsed = urllib.parse.urlsplit(stream_url)
    scheme = parsed.scheme or "https"
    url_no_scheme = stream_url.split("://", 1)[1] if "://" in stream_url else stream_url
    quoted_title = urllib.parse.quote(file_name, safe="")
    quoted_url = urllib.parse.quote(stream_url, safe="")
    intent_mime = f"{media_kind}/*" if media_kind in ("video", "audio") else "*/*"

    vlc_android = (
        f"intent://{url_no_scheme}"
        f"#Intent;scheme={scheme};package=org.videolan.vlc;type={intent_mime};S.title={quoted_title};end;"
    )
    vlc_scheme = f"vlc://{stream_url}"
    mx_free = (
        f"intent://{url_no_scheme}"
        f"#Intent;scheme={scheme};package=com.mxtech.videoplayer.ad;type={intent_mime};S.title={quoted_title};end;"
    )
    mx_pro = (
        f"intent://{url_no_scheme}"
        f"#Intent;scheme={scheme};package=com.mxtech.videoplayer.pro;type={intent_mime};S.title={quoted_title};end;"
    )
    playit_url = f"playit://playerv2/video?url={quoted_url}&title={quoted_title}"
    return vlc_android, vlc_scheme, mx_free, mx_pro, playit_url


async def fetch_properties(message_id):
    _, file_properties = await get_cached_file_properties(message_id)
    file_name = file_properties.file_name if file_properties.file_name \
        else f"{secrets.token_hex(2)}.jpeg"
    guessed_mime = mimetypes.guess_type(file_name)[0]
    mime_type = file_properties.mime_type if file_properties.mime_type \
        else (guessed_mime or "application/octet-stream")
    return file_name, mime_type, file_properties.file_size


async def render_page(message_id, user_agent: str = ""):
    is_android = "android" in (user_agent or "").lower()
    cache_key = (message_id, is_android)
    cached_html = _page_cache.get(cache_key)
    if cached_html is not None:
        return cached_html

    file_name, mime_type, file_size_bytes = await fetch_properties(message_id)
    base_url = URL if URL.endswith("/") else f"{URL}/"
    stream_url = urllib.parse.urljoin(base_url, str(message_id))
    download_url = urllib.parse.urljoin(base_url, f"download/{message_id}")

    safe_name = html_lib.escape(file_name, quote=True)
    safe_stream_url = html_lib.escape(stream_url, quote=True)
    safe_download_url = html_lib.escape(download_url, quote=True)
    file_size = html_lib.escape(get_size(file_size_bytes or 0) or "Unknown size", quote=True)

    mime_lower = mime_type.lower()
    is_video = mime_lower in _VIDEO_FORMATS or mime_lower.startswith("video/")
    is_audio = mime_lower in _AUDIO_FORMATS or mime_lower.startswith("audio/")
    media_kind = "video" if is_video else ("audio" if is_audio else "file")

    vlc_android, vlc_scheme, mx_free, mx_pro, playit_url = _build_player_urls(stream_url, file_name, media_kind)
    vlc_href = vlc_android if is_android else vlc_scheme

    if is_video or is_audio:
        template = await _load_template('web/template/req.html')
        heading = html_lib.escape(f"{'Watch' if is_video else 'Listen'} {file_name}", quote=True)
        media_label = "Video" if is_video else "Audio"
        if is_video:
            player_block = (
                f'<div class="player-shell">'
                f'<video id="player" class="player" controls playsinline preload="metadata">'
                f'<source src="{safe_stream_url}" type="{html_lib.escape(mime_type, quote=True)}">'
                f'</video>'
                f'</div>'
            )
        else:
            player_block = (
                f'<div class="audio-shell">'
                f'<div class="audio-badge" aria-hidden="true">♪</div>'
                f'<audio id="player" class="player" controls preload="metadata">'
                f'<source src="{safe_stream_url}" type="{html_lib.escape(mime_type, quote=True)}">'
                f'</audio>'
                f'</div>'
            )
        replacements = {
            "__HEADING__": heading,
            "__PLAYER_BLOCK__": player_block,
            "__MEDIA_LABEL__": media_label,
            "__FILE_SIZE__": file_size,
            "__FILE_NAME__": safe_name,
            "__VLC_HREF__": html_lib.escape(vlc_href, quote=True),
            "__MX_URL__": html_lib.escape(mx_free, quote=True),
            "__PLAYIT_URL__": html_lib.escape(playit_url, quote=True),
            "__DOWNLOAD_URL__": safe_download_url,
            "__STREAM_URL_JSON__": _js_json(stream_url),
            "__VLC_ANDROID_JSON__": _js_json(vlc_android),
            "__VLC_SCHEME_JSON__": _js_json(vlc_scheme),
            "__MX_FREE_JSON__": _js_json(mx_free),
            "__MX_PRO_JSON__": _js_json(mx_pro),
        }
    else:
        template = await _load_template('web/template/dl.html')
        heading = html_lib.escape(f"Download {file_name}", quote=True)
        replacements = {
            "__HEADING__": heading,
            "__FILE_SIZE__": file_size,
            "__FILE_NAME__": safe_name,
            "__DOWNLOAD_URL__": safe_download_url,
            "__VLC_HREF__": html_lib.escape(vlc_href, quote=True),
            "__STREAM_URL_JSON__": _js_json(stream_url),
            "__VLC_ANDROID_JSON__": _js_json(vlc_android),
            "__VLC_SCHEME_JSON__": _js_json(vlc_scheme),
        }

    html = template
    for placeholder, val in replacements.items():
        html = html.replace(placeholder, val)
    _page_cache[cache_key] = html
    return html
