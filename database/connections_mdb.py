import logging
from cache_utils import TTLCache
from database.mongo_client import db as mydb

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

mycol = mydb['CONNECTION']

_active_conn_cache = TTLCache(maxsize=8192, ttl=1800)


async def add_connection(group_id, user_id):
    query = await mycol.find_one(
        {"_id": user_id},
        {"_id": 0, "active_group": 0}
    )
    if query is not None:
        group_ids = [x["group_id"] for x in query["group_details"]]
        if group_id in group_ids:
            return False

    group_details = {
        "group_id": group_id
    }

    if query is None:
        data = {
            '_id': user_id,
            'group_details': [group_details],
            'active_group': group_id,
        }
        try:
            await mycol.insert_one(data)
            _active_conn_cache[user_id] = int(group_id) if group_id is not None else None
            return True
        except Exception:
            logger.exception('Some error occurred!', exc_info=True)
    else:
        try:
            await mycol.update_one(
                {'_id': user_id},
                {
                    "$push": {"group_details": group_details},
                    "$set": {"active_group": group_id}
                }
            )
            _active_conn_cache[user_id] = int(group_id) if group_id is not None else None
            return True
        except Exception:
            logger.exception('Some error occurred!', exc_info=True)


async def active_connection(user_id):
    if user_id in _active_conn_cache:
        return _active_conn_cache.get(user_id)

    query = await mycol.find_one(
        {"_id": user_id},
        {"_id": 0, "group_details": 0}
    )
    if not query:
        _active_conn_cache[user_id] = None
        return None

    group_id = query['active_group']
    result = int(group_id) if group_id is not None else None
    _active_conn_cache[user_id] = result
    return result


async def all_connections(user_id):
    query = await mycol.find_one(
        {"_id": user_id},
        {"_id": 0, "active_group": 0}
    )
    if query is not None:
        return [x["group_id"] for x in query["group_details"]]
    else:
        return None


async def if_active(user_id, group_id):
    query = await mycol.find_one(
        {"_id": user_id},
        {"_id": 0, "group_details": 0}
    )
    return query is not None and query['active_group'] == group_id


async def make_active(user_id, group_id):
    update = await mycol.update_one(
        {'_id': user_id},
        {"$set": {"active_group": group_id}}
    )
    if update.modified_count != 0:
        _active_conn_cache[user_id] = int(group_id) if group_id is not None else None
        return True
    return False


async def make_inactive(user_id):
    update = await mycol.update_one(
        {'_id': user_id},
        {"$set": {"active_group": None}}
    )
    if update.modified_count != 0:
        _active_conn_cache[user_id] = None
        return True
    return False


async def delete_connection(user_id, group_id):
    try:
        update = await mycol.update_one(
            {"_id": user_id},
            {"$pull": {"group_details": {"group_id": group_id}}}
        )
        if update.modified_count == 0:
            return False
        query = await mycol.find_one(
            {"_id": user_id},
            {"_id": 0}
        )
        if query and len(query["group_details"]) >= 1:
            if query['active_group'] == group_id:
                prvs_group_id = query["group_details"][-1]["group_id"]
                await mycol.update_one(
                    {'_id': user_id},
                    {"$set": {"active_group": prvs_group_id}}
                )
                _active_conn_cache[user_id] = int(prvs_group_id) if prvs_group_id is not None else None
        else:
            await mycol.update_one(
                {'_id': user_id},
                {"$set": {"active_group": None}}
            )
            _active_conn_cache[user_id] = None
        return True
    except Exception as e:
        logger.exception(f'Some error occurred! {e}', exc_info=True)
        return False
