import asyncio
import logging
from pyrogram import enums
from cache_utils import TTLCache
from database.mongo_client import db as mydb

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

_indexed_collections = set()
_gfilters_cache = TTLCache(maxsize=64, ttl=3600)
_gfilter_doc_cache = TTLCache(maxsize=4096, ttl=3600)


async def _ensure_text_index(col_name, mycol):
    if col_name not in _indexed_collections:
        try:
            await mycol.create_index('text')
            _indexed_collections.add(col_name)
        except Exception:
            logger.exception('Failed to ensure gfilter index', exc_info=True)


def _invalidate_gfilter_cache(col_name, text=None):
    _gfilters_cache.pop(col_name, None)
    if text is None:
        prefix = (col_name,)
        for k in list(_gfilter_doc_cache.keys()):
            if k[:1] == prefix:
                _gfilter_doc_cache.pop(k, None)
    else:
        _gfilter_doc_cache.pop((col_name, str(text)), None)


async def add_gfilter(gfilters, text, reply_text, btn, file, alert):
    col_name = str(gfilters)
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
        _invalidate_gfilter_cache(col_name, text)
    except Exception:
        logger.exception('Some error occured!', exc_info=True)


async def find_gfilter(gfilters, name):
    col_name = str(gfilters)
    cache_key = (col_name, str(name))
    if cache_key in _gfilter_doc_cache:
        return _gfilter_doc_cache.get(cache_key, (None, None, None, None))

    mycol = mydb[col_name]
    try:
        doc = await mycol.find_one({"text": name}, {"_id": 0})
        if not doc:
            return None, None, None, None
        result = (doc['reply'], doc['btn'], doc.get('alert'), doc['file'])
        _gfilter_doc_cache[cache_key] = result
        return result
    except Exception:
        return None, None, None, None


async def get_gfilters(gfilters):
    col_name = str(gfilters)
    cached = _gfilters_cache.get(col_name)
    if cached is not None:
        return cached

    mycol = mydb[col_name]
    texts = []
    try:
        cursor = mycol.find({}, {'text': 1, '_id': 0})
        async for doc in cursor:
            texts.append(doc['text'])
        _gfilters_cache[col_name] = texts
    except Exception:
        pass
    return texts


async def delete_gfilter(message, text, gfilters):
    col_name = str(gfilters)
    mycol = mydb[col_name]

    result = await mycol.delete_one({'text': text})
    if result.deleted_count == 1:
        _invalidate_gfilter_cache(col_name, text)
        await message.reply_text(
            f"'`{text}`'  deleted. I'll not respond to that gfilter anymore.",
            quote=True,
            parse_mode=enums.ParseMode.MARKDOWN
        )
    else:
        await message.reply_text("Couldn't find that gfilter!", quote=True)


async def del_allg(message, gfilters):
    col_name = str(gfilters)
    collections = await mydb.list_collection_names()
    if col_name not in collections:
        await message.edit_text("Nothing to Remove !")
        return

    mycol = mydb[col_name]
    try:
        await mycol.drop()
        _invalidate_gfilter_cache(col_name)
        _indexed_collections.discard(col_name)
        await message.edit_text(f"All gfilters has been removed !")
    except Exception:
        await message.edit_text("Couldn't remove all gfilters !")
        return


async def count_gfilters(gfilters):
    mycol = mydb[str(gfilters)]

    count = await mycol.count_documents({})
    return False if count == 0 else count


async def gfilter_stats():
    collections = await mydb.list_collection_names()

    if "CONNECTION" in collections:
        collections.remove("CONNECTION")

    counts = await asyncio.gather(*(mydb[c].count_documents({}) for c in collections))
    return len(collections), sum(counts)
