import asyncio
import logging
from struct import pack
import re
import base64
from pyrogram.file_id import FileId
from pymongo.errors import DuplicateKeyError, BulkWriteError
from umongo import Instance, Document, fields
from marshmallow.exceptions import ValidationError
from database.mongo_client import db
from info import COLLECTION_NAME, USE_CAPTION_FILTER, MAX_B_TN
from utils import get_settings, save_group_settings

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

FILE_NAME_CLEAN_RE = re.compile(r"[_\-.+(){}\[\]@]")
CAPTION_CLEAN_RE = re.compile(r"[.(){}\[\]@]")
SPACE_SEP_RE = re.compile(r'\s+')

instance = Instance.from_db(db)

@instance.register
class Media(Document):
    file_id = fields.StrField(attribute='_id')
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)

    class Meta:
        indexes = ('$file_name', )
        collection_name = COLLECTION_NAME


def _build_media_doc(media, file_type=None):
    """Build normalized MongoDB document matching Media schema."""
    file_id, file_ref = unpack_new_file_id(media.file_id)
    file_name = FILE_NAME_CLEAN_RE.sub(" ", str(media.file_name)).strip()
    caption = CAPTION_CLEAN_RE.sub(" ", str(media.caption)).strip() if media.caption else ""
    return {
        '_id': file_id,
        'file_ref': file_ref,
        'file_name': file_name,
        'file_size': media.file_size,
        'file_type': file_type,
        'mime_type': media.mime_type,
        'caption': caption if caption else file_name,
    }


def _compile_search_regex(query):
    """Compile a safe, ReDoS-resistant case-insensitive regex matching existing semantics."""
    query = query.strip()
    if not query:
        raw_pattern = '.'
    elif ' ' not in query:
        raw_pattern = r'(\b|[\.\+\-_])' + re.escape(query) + r'(\b|[\.\+\-_])'
    else:
        tokens = [re.escape(tok) for tok in SPACE_SEP_RE.split(query) if tok]
        raw_pattern = r'.*[\s\.\+\-_]'.join(tokens) if tokens else '.'
    return re.compile(raw_pattern, flags=re.IGNORECASE)


async def save_file(media, file_type=None):
    """Save file in database"""

    # TODO: Find better way to get same file_id for same media to avoid duplicates
    file_id, file_ref = unpack_new_file_id(media.file_id)
    file_name = FILE_NAME_CLEAN_RE.sub(" ", str(media.file_name)).strip()
    caption = CAPTION_CLEAN_RE.sub(" ", str(media.caption)).strip() if media.caption else ""
    try:
        file = Media(
            file_id=file_id,
            file_ref=file_ref,
            file_name=file_name,
            file_size=media.file_size,
            file_type=file_type,
            mime_type=media.mime_type,
            caption=caption if caption else file_name,
        )
    except ValidationError:
        logger.exception('Error occurred while saving file in database')
        return False, 2
    else:
        try:
            await file.commit()
        except DuplicateKeyError:      
            logger.warning(
                f'{getattr(media, "file_size", "NO_FILE")} is already saved in database'
            )

            return False, 0
        else:
            logger.info(f'{getattr(media, "file_size", "NO_FILE")} is saved to database')
            return True, 1


async def save_files_bulk(items):
    """Bulk-insert (media, file_type) tuples using unordered insert_many.

    Returns (saved_count, duplicate_count, error_count).
    """
    if not items:
        return 0, 0, 0

    docs = []
    errors = 0
    for media, file_type in items:
        try:
            docs.append(_build_media_doc(media, file_type=file_type))
        except Exception:
            logger.exception('Error occurred while preparing file for bulk insert')
            errors += 1

    if not docs:
        return 0, 0, errors

    try:
        result = await Media.collection.insert_many(docs, ordered=False)
        return len(result.inserted_ids), 0, errors
    except BulkWriteError as bwe:
        details = bwe.details or {}
        saved = details.get('nInserted', 0)
        duplicates = 0
        for err in details.get('writeErrors', ()):
            if err.get('code') == 11000:
                duplicates += 1
            else:
                errors += 1
        return saved, duplicates, errors


async def get_search_results(chat_id, query, file_type=None, max_results=10, offset=0, filter=False, lang=None):
    """For given query return (results, next_offset, total_results)"""
    if chat_id is not None:
        settings = await get_settings(int(chat_id))
        if 'max_btn' not in settings:
            await save_group_settings(int(chat_id), 'max_btn', False)
            settings = await get_settings(int(chat_id))
        max_results = 10 if settings['max_btn'] else int(MAX_B_TN)

    try:
        regex = _compile_search_regex(query)
    except re.error:
        return [], '', 0

    if USE_CAPTION_FILTER:
        search_filter = {'$or': [{'file_name': regex}, {'caption': regex}]}
    else:
        search_filter = {'file_name': regex}

    if file_type:
        search_filter['file_type'] = file_type

    if lang:
        lang_regex = re.compile(re.escape(lang.lower()), flags=re.IGNORECASE)
        lang_clause = {'$or': [{'caption': lang_regex}, {'file_name': lang_regex}]}
        search_filter = {'$and': [search_filter, lang_clause]}

    cursor = Media.find(search_filter).sort('$natural', -1).skip(offset).limit(max_results)
    total_results, files = await asyncio.gather(
        Media.count_documents(search_filter),
        cursor.to_list(length=max_results),
    )

    next_offset = offset + max_results
    if next_offset > total_results:
        next_offset = ''

    return files, next_offset, total_results

async def get_bad_files(query, file_type=None, filter=False):
    """For given query return (results, total_results)"""
    try:
        regex = _compile_search_regex(query)
    except re.error:
        return [], 0

    if USE_CAPTION_FILTER:
        search_filter = {'$or': [{'file_name': regex}, {'caption': regex}]}
    else:
        search_filter = {'file_name': regex}

    if file_type:
        search_filter['file_type'] = file_type

    cursor = Media.find(search_filter).sort('$natural', -1)
    files = await cursor.to_list(length=None)

    return files, len(files)

async def get_file_details(query):
    filter = {'file_id': query}
    cursor = Media.find(filter)
    filedetails = await cursor.to_list(length=1)
    return filedetails


def encode_file_id(s: bytes) -> str:
    r = b""
    n = 0

    for i in s + bytes([22]) + bytes([4]):
        if i == 0:
            n += 1
        else:
            if n:
                r += b"\x00" + bytes([n])
                n = 0

            r += bytes([i])

    return base64.urlsafe_b64encode(r).decode().rstrip("=")


def encode_file_ref(file_ref: bytes) -> str:
    return base64.urlsafe_b64encode(file_ref).decode().rstrip("=")


def unpack_new_file_id(new_file_id):
    """Return file_id, file_ref"""
    decoded = FileId.decode(new_file_id)
    file_id = encode_file_id(
        pack(
            "<iiqq",
            int(decoded.file_type),
            decoded.dc_id,
            decoded.media_id,
            decoded.access_hash
        )
    )
    file_ref = encode_file_ref(decoded.file_reference)
    return file_id, file_ref
