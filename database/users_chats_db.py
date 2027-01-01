import asyncio
import logging
from database.mongo_client import client as shared_client, db as shared_db
from info import DATABASE_NAME, DATABASE_URI, IMDB, IMDB_TEMPLATE, MELCOW_NEW_USERS, P_TTI_SHOW_OFF, SINGLE_BUTTON, SPELL_CHECK_REPLY, PROTECT_CONTENT, AUTO_DELETE, AUTO_FFILTER, MAX_BTN

logger = logging.getLogger(__name__)


class Database:
    
    def __init__(self, uri, database_name):
        self._client = shared_client
        self.db = shared_db
        self.col = self.db.users
        self.grp = self.db.groups


    default_verify = {
        'is_verified': False,
        'verified_time': 0,
        'verify_token': "",
        'link': ""
    }

    async def ensure_indexes(self):
        """Ensure lookup indexes exist on users and groups collections."""
        try:
            await self.col.create_index('id', unique=True)
        except Exception as e:
            logger.warning(f"Could not create unique index on users.id, falling back to non-unique: {e}")
            await self.col.create_index('id')
        try:
            await self.grp.create_index('id', unique=True)
        except Exception as e:
            logger.warning(f"Could not create unique index on groups.id, falling back to non-unique: {e}")
            await self.grp.create_index('id')
        await asyncio.gather(
            self.col.create_index('ban_status.is_banned'),
            self.grp.create_index('chat_status.is_disabled'),
        )

    def new_user(self, id, name):
        return dict(
            id = id,
            name = name,
            ban_status=dict(
                is_banned=False,
                ban_reason="",
            ),
            verify_status=dict(
                is_verified=False,
                verified_time="",
                verify_token="",
                link=""
        ))


    def new_group(self, id, title):
        return dict(
            id = id,
            title = title,
            chat_status=dict(
                is_disabled=False,
                reason="",
            ),
        )
    
    async def add_user(self, id, name):
        user = self.new_user(id, name)
        await self.col.insert_one(user)
    
    async def is_user_exist(self, id):
        user = await self.col.find_one({'id':int(id)}, {'_id': 1})
        return bool(user)
    
    async def total_users_count(self):
        return await self.col.estimated_document_count()
    
    async def remove_ban(self, id):
        ban_status = dict(
            is_banned=False,
            ban_reason=''
        )
        await self.col.update_one({'id': id}, {'$set': {'ban_status': ban_status}})
    
    async def ban_user(self, user_id, ban_reason="No Reason"):
        ban_status = dict(
            is_banned=True,
            ban_reason=ban_reason
        )
        await self.col.update_one({'id': user_id}, {'$set': {'ban_status': ban_status}})

    async def get_ban_status(self, id):
        default = dict(
            is_banned=False,
            ban_reason=''
        )
        user = await self.col.find_one({'id':int(id)}, {'ban_status': 1, '_id': 0})
        if not user:
            return default
        return user.get('ban_status', default)

    async def get_all_users(self, projection=None):
        return self.col.find({}, projection)
    

    async def delete_user(self, user_id):
        await self.col.delete_many({'id': int(user_id)})


    async def get_banned(self):
        users_cursor = self.col.find({'ban_status.is_banned': True}, {'id': 1, '_id': 0})
        chats_cursor = self.grp.find({'chat_status.is_disabled': True}, {'id': 1, '_id': 0})
        users, chats = await asyncio.gather(
            users_cursor.to_list(length=None),
            chats_cursor.to_list(length=None),
        )
        b_chats = {chat['id'] for chat in chats}
        b_users = {user['id'] for user in users}
        return b_users, b_chats
    


    async def add_chat(self, chat, title):
        chat = self.new_group(chat, title)
        await self.grp.insert_one(chat)
    

    async def get_chat(self, chat):
        chat = await self.grp.find_one({'id':int(chat)}, {'chat_status': 1, '_id': 0})
        return False if not chat else chat.get('chat_status')
    

    async def re_enable_chat(self, id):
        chat_status=dict(
            is_disabled=False,
            reason="",
            )
        await self.grp.update_one({'id': int(id)}, {'$set': {'chat_status': chat_status}})
        
    async def update_settings(self, id, settings):
        await self.grp.update_one({'id': int(id)}, {'$set': {'settings': settings}})
        
    
    async def get_settings(self, id):
        default = {
            'button': SINGLE_BUTTON,
            'botpm': P_TTI_SHOW_OFF,
            'file_secure': PROTECT_CONTENT,
            'imdb': IMDB,
            'spell_check': SPELL_CHECK_REPLY,
            'welcome': MELCOW_NEW_USERS,
            'auto_delete': AUTO_DELETE,
            'auto_ffilter': AUTO_FFILTER,
            'max_btn': MAX_BTN,
            'template': IMDB_TEMPLATE
        }
        chat = await self.grp.find_one({'id':int(id)}, {'settings': 1, '_id': 0})
        if chat:
            return chat.get('settings', default)
        return default
    

    async def disable_chat(self, chat, reason="No Reason"):
        chat_status=dict(
            is_disabled=True,
            reason=reason,
            )
        await self.grp.update_one({'id': int(chat)}, {'$set': {'chat_status': chat_status}})
        

    async def get_verify_status(self, user_id):
        user = await self.col.find_one({'id':int(user_id)}, {'verify_status': 1, '_id': 0})
        if user:
            return user.get('verify_status', self.default_verify.copy())
        return self.default_verify.copy()
        

    async def update_verify_status(self, user_id, verify):
        await self.col.update_one({'id': int(user_id)}, {'$set': {'verify_status': verify}})

    async def reset_all_token(self):
        filter = {}
        update_doc = {
            "$set": {
                "verify_status": {
                    "is_verified": False,
                    "verified_time": "",
                    "verify_token": "",
                    "link": ""
                }
            }
        }
        update_result = await self.col.update_many(filter, update_doc)
        return update_result.modified_count

    async def total_chat_count(self):
        return await self.grp.estimated_document_count()
    

    async def get_all_chats(self, projection=None):
        return self.grp.find({}, projection)


    async def get_db_size(self):
        return (await self.db.command("dbstats"))['dataSize']


db = Database(DATABASE_URI, DATABASE_NAME)
