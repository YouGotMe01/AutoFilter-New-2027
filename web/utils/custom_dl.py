import asyncio
import logging
import math
from typing import Union
from pyrogram.types import Message
from cache_utils import TTLCache
from info import BIN_CHANNEL
from utils import temp, get_floodwait_seconds
from pyrogram import Client, utils, raw
from pyrogram.session import Session, Auth
from pyrogram.errors import AuthBytesInvalid, FileReferenceExpired, FloodWait
from pyrogram.file_id import FileId, FileType, ThumbnailSource

logger = logging.getLogger(__name__)

_msg_props_cache = TTLCache(maxsize=1024, ttl=600)


async def chunk_size(length):
    if length <= 0:
        return 4096
    return 2 ** max(min(math.ceil(math.log2(length / 1024)), 10), 2) * 1024


async def offset_fix(offset, chunksize):
    offset -= offset % chunksize
    return offset


async def get_cached_file_properties(message_id: int, force_refresh: bool = False):
    """Fetch and cache (media_msg, file_properties) for a BIN_CHANNEL message."""
    if not force_refresh:
        cached = _msg_props_cache.get(message_id)
        if cached is not None:
            return cached
    media_msg = await temp.BOT.get_messages(BIN_CHANNEL, message_id)
    file_properties = await tg_custom_yield.generate_file_properties(media_msg)
    result = (media_msg, file_properties)
    _msg_props_cache[message_id] = result
    return result


class TGCustomYield:
    def __init__(self):
        """ A custom method to stream files from telegram.
        functions:
            generate_file_properties: returns the properties for a media on a specific message contained in FileId class.
            generate_media_session: returns the media session for the DC that contains the media file on the message.
            yield_file: yield a file from telegram servers for streaming.
        """
        self._dc_locks = {}

    @property
    def main_bot(self):
        return temp.BOT

    def _get_dc_lock(self, dc_id: int) -> asyncio.Lock:
        lock = self._dc_locks.get(dc_id)
        if lock is None:
            lock = asyncio.Lock()
            self._dc_locks[dc_id] = lock
        return lock

    @staticmethod
    async def generate_file_properties(msg: Message):
        error_message = "This message doesn't contain any downloadable media"
        available_media = ("audio", "document", "photo", "sticker", "animation", "video", "voice", "video_note")

        if isinstance(msg, Message):
            for kind in available_media:
                media = getattr(msg, kind, None)

                if media is not None:
                    break
            else:
                raise ValueError(error_message)
        else:
            media = msg

        if isinstance(media, str):
            file_id_str = media
        else:
            file_id_str = media.file_id

        file_id_obj = FileId.decode(file_id_str)

        # The below lines are added to avoid a break in routes.py
        setattr(file_id_obj, "file_size", getattr(media, "file_size", 0))
        setattr(file_id_obj, "mime_type", getattr(media, "mime_type", ""))
        setattr(file_id_obj, "file_name", getattr(media, "file_name", ""))

        return file_id_obj

    async def generate_media_session(self, client: Client, msg: Message, data: FileId = None):
        if data is None:
            data = await self.generate_file_properties(msg)

        media_session = client.media_sessions.get(data.dc_id, None)
        if media_session is not None:
            return media_session

        async with self._get_dc_lock(data.dc_id):
            media_session = client.media_sessions.get(data.dc_id, None)
            if media_session is not None:
                return media_session

            if data.dc_id != await client.storage.dc_id():
                media_session = Session(
                    client, data.dc_id, await Auth(client, data.dc_id, await client.storage.test_mode()).create(),
                    await client.storage.test_mode(), is_media=True
                )
                await media_session.start()

                for _ in range(3):
                    exported_auth = await client.invoke(
                        raw.functions.auth.ExportAuthorization(
                            dc_id=data.dc_id
                        )
                    )

                    try:
                        await media_session.send(
                            raw.functions.auth.ImportAuthorization(
                                id=exported_auth.id,
                                bytes=exported_auth.bytes
                            )
                        )
                    except AuthBytesInvalid:
                        continue
                    else:
                        break
                else:
                    await media_session.stop()
                    raise AuthBytesInvalid
            else:
                media_session = Session(
                    client, data.dc_id, await client.storage.auth_key(),
                    await client.storage.test_mode(), is_media=True
                )
                await media_session.start()

            client.media_sessions[data.dc_id] = media_session

        return media_session

    @staticmethod
    async def get_location(file_id: FileId):
        file_type = file_id.file_type

        if file_type == FileType.CHAT_PHOTO:
            if file_id.chat_id > 0:
                peer = raw.types.InputPeerUser(
                    user_id=file_id.chat_id,
                    access_hash=file_id.chat_access_hash
                )
            else:
                if file_id.chat_access_hash == 0:
                    peer = raw.types.InputPeerChat(
                        chat_id=-file_id.chat_id
                    )
                else:
                    peer = raw.types.InputPeerChannel(
                        channel_id=utils.get_channel_id(file_id.chat_id),
                        access_hash=file_id.chat_access_hash
                    )

            location = raw.types.InputPeerPhotoFileLocation(
                peer=peer,
                volume_id=file_id.volume_id,
                local_id=file_id.local_id,
                big=file_id.thumbnail_source == ThumbnailSource.CHAT_PHOTO_BIG
            )
        elif file_type == FileType.PHOTO:
            location = raw.types.InputPhotoFileLocation(
                id=file_id.media_id,
                access_hash=file_id.access_hash,
                file_reference=file_id.file_reference,
                thumb_size=file_id.thumbnail_size
            )
        else:
            location = raw.types.InputDocumentFileLocation(
                id=file_id.media_id,
                access_hash=file_id.access_hash,
                file_reference=file_id.file_reference,
                thumb_size=file_id.thumbnail_size
            )

        return location

    async def _send_get_file(self, media_session, location, offset, limit):
        while True:
            try:
                return await media_session.send(
                    raw.functions.upload.GetFile(
                        location=location,
                        offset=offset,
                        limit=limit,
                    )
                )
            except FloodWait as e:
                await asyncio.sleep(get_floodwait_seconds(e))

    async def yield_file(self, media_msg: Message, offset: int, first_part_cut: int,
                         last_part_cut: int, part_count: int, chunk_size: int,
                         data: FileId = None, message_id: int = None) -> Union[str, None]: #pylint: disable=unsubscriptable-object
        client = self.main_bot
        if data is None:
            data = await self.generate_file_properties(media_msg)
        media_session = await self.generate_media_session(client, media_msg, data=data)

        current_part = 1
        refreshed = False
        location = await self.get_location(data)

        while current_part <= part_count:
            try:
                r = await self._send_get_file(media_session, location, offset, chunk_size)
            except FileReferenceExpired:
                if message_id is not None and not refreshed:
                    refreshed = True
                    media_msg, data = await get_cached_file_properties(message_id, force_refresh=True)
                    location = await self.get_location(data)
                    r = await self._send_get_file(media_session, location, offset, chunk_size)
                else:
                    raise

            if not isinstance(r, raw.types.upload.File):
                break
            chunk = r.bytes
            if not chunk:
                break

            if part_count == 1:
                yield chunk[first_part_cut:last_part_cut]
                break
            elif current_part == 1:
                yield chunk[first_part_cut:]
            elif current_part == part_count:
                yield chunk[:last_part_cut]
                break
            else:
                yield chunk

            offset += chunk_size
            current_part += 1
            await asyncio.sleep(0)

    async def download_as_bytesio(self, media_msg: Message):
        client = self.main_bot
        data = await self.generate_file_properties(media_msg)
        media_session = await self.generate_media_session(client, media_msg, data=data)

        location = await self.get_location(data)

        limit = 1024 * 1024
        offset = 0

        r = await self._send_get_file(media_session, location, offset, limit)

        if isinstance(r, raw.types.upload.File):
            m_file = []
            while True:
                chunk = r.bytes
                if not chunk:
                    break
                m_file.append(chunk)
                offset += limit
                r = await self._send_get_file(media_session, location, offset, limit)
            return m_file


tg_custom_yield = TGCustomYield()
