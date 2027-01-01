from pyrogram import Client, filters
from pyrogram.errors import FloodWait, MessageNotModified
import datetime
import time
from database.users_chats_db import db
from info import ADMINS
from utils import broadcast_messages, broadcast_messages_group, get_floodwait_seconds
import asyncio

_BROADCAST_BATCH = 20


async def _safe_edit(msg, text):
    try:
        await msg.edit(text)
    except MessageNotModified:
        pass
    except FloodWait as e:
        await asyncio.sleep(get_floodwait_seconds(e))
    except Exception:
        pass


@Client.on_message(filters.command("broadcast") & filters.user(ADMINS) & filters.reply)
async def verupikkals(bot, message):
    users = await db.get_all_users(projection={'id': 1, '_id': 0})
    b_msg = message.reply_to_message
    sts = await message.reply_text(
        text='🔊 Broadcasting your messages...'
    )
    start_time = time.time()
    total_users = await db.total_users_count()
    done = 0
    blocked = 0
    deleted = 0
    failed = 0
    success = 0
    batch = []

    async def _flush():
        nonlocal done, blocked, deleted, failed, success
        if not batch:
            return
        results = await asyncio.gather(*(broadcast_messages(uid, b_msg) for uid in batch))
        batch.clear()
        for pti, sh in results:
            if pti:
                success += 1
            elif sh == "Blocked":
                blocked += 1
            elif sh == "Deleted":
                deleted += 1
            elif sh == "Error":
                failed += 1
            done += 1
        await _safe_edit(
            sts,
            f"Broadcast in progress:\n\nTotal Users {total_users}\nCompleted: {done} / {total_users}\nSuccess: {success}\nBlocked: {blocked}\nDeleted: {deleted}",
        )
        await asyncio.sleep(0.8)

    async for user in users:
        batch.append(int(user['id']))
        if len(batch) >= _BROADCAST_BATCH:
            await _flush()
    await _flush()

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await _safe_edit(
        sts,
        f"Broadcast Completed:\nCompleted in {time_taken} seconds.\n\nTotal Users {total_users}\nCompleted: {done} / {total_users}\nSuccess: {success}\nBlocked: {blocked}\nDeleted: {deleted}",
    )


@Client.on_message(filters.command("group_broadcast") & filters.user(ADMINS) & filters.reply)
async def broadcast_group(bot, message):
    groups = await db.get_all_chats(projection={'id': 1, '_id': 0})
    b_msg = message.reply_to_message
    sts = await message.reply_text(
        text='🔊 Broadcasting your messages To Groups...'
    )
    start_time = time.time()
    total_groups = await db.total_chat_count()
    done = 0
    failed = 0
    success = 0
    batch = []

    async def _flush():
        nonlocal done, failed, success
        if not batch:
            return
        results = await asyncio.gather(*(broadcast_messages_group(gid, b_msg) for gid in batch))
        batch.clear()
        for pti, sh in results:
            if pti:
                success += 1
            elif sh == "Error":
                failed += 1
            done += 1
        await _safe_edit(
            sts,
            f"Broadcast in progress:\n\nTotal Groups {total_groups}\nCompleted: {done} / {total_groups}\nSuccess: {success}",
        )
        await asyncio.sleep(0.8)

    async for group in groups:
        batch.append(int(group['id']))
        if len(batch) >= _BROADCAST_BATCH:
            await _flush()
    await _flush()

    time_taken = datetime.timedelta(seconds=int(time.time() - start_time))
    await _safe_edit(
        sts,
        f"Broadcast Completed:\nCompleted in {time_taken} seconds.\n\nTotal Groups {total_groups}\nCompleted: {done} / {total_groups}\nSuccess: {success}",
    )
