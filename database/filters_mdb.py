import asyncio
import logging
from pyrogram import enums
from cache_utils import TTLCache
from database.mongo_client import db as mydb

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

_indexed_collections = set()
_filters_cache = TTLCache(maxsize=1024, ttl=3600)
_filter_doc_cache = TTLCache(maxsize=4096, ttl=3600)


async def _ensure_text_index(col_name, mycol):
    if col_name not in _indexed_collections:
        try:
            await mycol.create_index('text')
            _indexed_collections.add(col_name)
        except Exception:
            logger.exception('Failed to ensure filter index', exc_info=True)


def _invalidate_group_cache(col_name, text=None):
    _filters_cache.pop(col_name, None)
    if text is None:
        prefix = (col_name,)
        for k in list(_filter_doc_cache.keys()):
            if k[:1] == prefix:
                _filter_doc_cache.pop(k, None)
    else:
        _filter_doc_cache.pop((col_name, str(text)), None)


async def add_filter(grp_id, text, reply_text, btn, file, alert):
    col_name = str(grp_id)
    mycol = mydb[col_name]
    await _ensure_text_index(col_name, mycol)

    data = {
        'text': str(text),
        'reply': str(reply_text),
        'btn': str(btn),
        'file': str(file),
        'alert': str(alert)
    }

    try:
        await mycol.update_one({'text': str(text)}, {"$set": data}, upsert=True)
        _invalidate_group_cache(col_name, text)
    except Exception:
        logger.exception('Some error occured!', exc_info=True)


async def find_filter(group_id, name):
    col_name = str(group_id)
    cache_key = (col_name, str(name))
    if cache_key in _filter_doc_cache:
        return _filter_doc_cache.get(cache_key, (None, None, None, None))

    mycol = mydb[col_name]
    try:
        doc = await mycol.find_one({"text": name}, {"_id": 0})
        if not doc:
            return None, None, None, None
        result = (doc['reply'], doc['btn'], doc.get('alert'), doc['file'])
        _filter_doc_cache[cache_key] = result
        return result
    except Exception:
        return None, None, None, None


async def get_filters(group_id):
    col_name = str(group_id)
    cached = _filters_cache.get(col_name)
    if cached is not None:
        return cached

    mycol = mydb[col_name]
    texts = []
    try:
        cursor = mycol.find({}, {'text': 1, '_id': 0})
        async for doc in cursor:
            texts.append(doc['text'])
        _filters_cache[col_name] = texts
    except Exception:
        pass
    return texts


async def delete_filter(message, text, group_id):
    col_name = str(group_id)
    mycol = mydb[col_name]

    result = await mycol.delete_one({'text': text})
    if result.deleted_count == 1:
        _invalidate_group_cache(col_name, text)
        await message.reply_text(
            f"'`{text}`'  deleted. I'll not respond to that filter anymore.",
            quote=True,
            parse_mode=enums.ParseMode.MARKDOWN
        )
    else:
        await message.reply_text("Couldn't find that filter!", quote=True)


async def del_all(message, group_id, title):
    col_name = str(group_id)
    collections = await mydb.list_collection_names()
    if col_name not in collections:
        await message.edit_text(f"Nothing to remove in {title}!")
        return

    mycol = mydb[col_name]
    try:
        await mycol.drop()
        _invalidate_group_cache(col_name)
        _indexed_collections.discard(col_name)
        await message.edit_text(f"All filters from {title} has been removed")
    except Exception:
        await message.edit_text("Couldn't remove all filters from group!")
        return


async def count_filters(group_id):
    mycol = mydb[str(group_id)]

    count = await mycol.count_documents({})
    return False if count == 0 else count


async def filter_stats():
    collections = await mydb.list_collection_names()

    if "CONNECTION" in collections:
        collections.remove("CONNECTION")

    counts = await asyncio.gather(*(mydb[c].count_documents({}) for c in collections))
    return len(collections), sum(counts)
