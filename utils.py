from collections import OrderedDict
import logging
from pyrogram.errors import InputUserDeactivated, UserNotParticipant, FloodWait, UserIsBlocked, PeerIdInvalid
from info import AUTH_CHANNEL, LONG_IMDB_DESCRIPTION, MAX_LIST_ELM, CUSTOM_FILE_CAPTION, UPDATES_CHNL
from imdb import Cinemagoer 
import aiohttp
import asyncio
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from pyrogram import enums
#from typing import Union
from random import choice 
import re
import os
import time
import pytz
from datetime import datetime
from typing import List, Any, Union, Optional, AsyncGenerator
from cache_utils import TTLCache
from database.users_chats_db import db
from shortzy import Shortzy

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

BTN_URL_REGEX = re.compile(
    r"(\[([^\[]+?)\]\((buttonurl|buttonalert):(?:/{0,2})(.+?)(:same)?\))"
)
YEAR_END_RE = re.compile(r'[1-2]\d{3}$', re.IGNORECASE)
YEAR_ANY_RE = re.compile(r'[1-2]\d{3}', re.IGNORECASE)
CHNL_PATTERNS = [
    re.compile(r'^([\w\s-]+)\s(S\d{2})\s?(E(P|p)|E)\d{2}\s'),
    re.compile(r'^([\w\.-]+)\.(S\d{2})(E(P|p)|E|e)\d{2}\.'),
    re.compile(r'^([\w\s]+)\s(\d{4})\s(.*?)\s'),
    re.compile(r'^([\w\.]+)\.(\d{4})\.(.*?)\.'),
]
LANGUAGE_KEYWORDS = ("tamil", "telugu", "malayalam", "kannada", "english", "hindi", "korean", "japanese")

imdb = Cinemagoer() 

BANNED = {}
SMART_OPEN = '“'
SMART_CLOSE = '”'
START_CHAR = ('\'', '"', SMART_OPEN)
_UPDATE_LIST_MAX = 10000
update_list = OrderedDict()
_shortzy_cache = {}
_background_tasks = set()


def get_floodwait_seconds(exc):
    """Return FloodWait delay across Pyrogram v1/v2 and Pyrofork."""
    return getattr(exc, 'value', getattr(exc, 'x', 5))


def _track_task(task):
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


async def _delete_messages_later(client, chat_id, msg_ids, delay):
    try:
        if delay > 0:
            await asyncio.sleep(delay)
        if not msg_ids:
            return
        for chunk in split_list(list(msg_ids), 100):
            while True:
                try:
                    await client.delete_messages(chat_id, chunk)
                    break
                except FloodWait as e:
                    await asyncio.sleep(get_floodwait_seconds(e))
                except Exception:
                    break
    except asyncio.CancelledError:
        pass
    except Exception:
        pass


def schedule_delete_ids(client, chat_id, msg_ids, delay):
    """Schedule non-blocking deletion of message IDs without holding Pyrogram workers."""
    valid_ids = [mid for mid in msg_ids if mid is not None]
    if not valid_ids:
        return None
    return _track_task(asyncio.create_task(_delete_messages_later(client, chat_id, valid_ids, delay)))


def schedule_delete(delay, *messages, client=None):
    """Schedule non-blocking batched deletion of Pyrogram Message objects."""
    by_chat = {}
    fallback_client = client
    for msg in messages:
        if msg is None:
            continue
        chat = getattr(msg, 'chat', None)
        msg_id = getattr(msg, 'id', None)
        if chat is None or msg_id is None:
            continue
        if fallback_client is None:
            fallback_client = getattr(msg, '_client', None) or temp.BOT
        by_chat.setdefault(chat.id, []).append(msg_id)
    if not fallback_client:
        return
    for chat_id, msg_ids in by_chat.items():
        schedule_delete_ids(fallback_client, chat_id, msg_ids, delay)


# temp db for banned 
class temp(object):
    BANNED_USERS = set()
    BANNED_CHATS = set()
    ME = None
    CURRENT=int(os.environ.get("SKIP", 2))
    CANCEL = False
    MELCOW = TTLCache(maxsize=1024, ttl=3600)
    FILES = TTLCache(maxsize=4096, ttl=1800)
    U_NAME = None
    B_NAME = None
    SETTINGS = TTLCache(maxsize=2048, ttl=3600)
    FILES_IDS = TTLCache(maxsize=4096, ttl=1800)
    SPELL_CHECK = TTLCache(maxsize=2048, ttl=900)
    BIN_CACHE = TTLCache(maxsize=4096, ttl=86400)
    CHAT_CACHE = TTLCache(maxsize=1024, ttl=600)
    POSTER_CACHE = TTLCache(maxsize=2048, ttl=3600)
    BOT = None

async def is_subscribed(bot, query):
    try:
        user = await bot.get_chat_member(AUTH_CHANNEL, query.from_user.id)
    except UserNotParticipant:
        pass
    except Exception as e:
        logger.exception(e)
    else:
        if user.status != enums.ChatMemberStatus.BANNED:
            return True

    return False

async def get_poster(query, bulk=False, id=False, file=None):
    year = None
    if not id:
        query = (query.strip()).lower()
        title = query
        year_matches = YEAR_END_RE.findall(query)
        if year_matches:
            year = list_to_str(year_matches[:1])
            title = (query.replace(year, "")).strip()
        elif file is not None:
            year_matches = YEAR_ANY_RE.findall(file)
            if year_matches:
                year = list_to_str(year_matches[:1])
        cache_key = ('search', title, year, bool(bulk))
        cached = temp.POSTER_CACHE.get(cache_key)
        if cached is not None:
            return cached
        movieid = await asyncio.to_thread(imdb.search_movie, title.lower(), results=10)
        if not movieid:
            return None
        if year:
            filtered = list(filter(lambda k: str(k.get('year')) == str(year), movieid))
            if not filtered:
                filtered = movieid
        else:
            filtered = movieid
        movieid = list(filter(lambda k: k.get('kind') in ['movie', 'tv series'], filtered))
        if not movieid:
            movieid = filtered
        if bulk:
            temp.POSTER_CACHE[cache_key] = movieid
            return movieid
        movieid = movieid[0].movieID
    else:
        movieid = query
        cache_key = ('id', str(movieid), False, None)
        cached = temp.POSTER_CACHE.get(cache_key)
        if cached is not None:
            return cached
    movie = await asyncio.to_thread(imdb.get_movie, movieid)
    if not movie:
        return None
    if movie.get("original air date"):
        date = movie["original air date"]
    elif movie.get("year"):
        date = movie.get("year")
    else:
        date = "N/A"
    plot = ""
    if not LONG_IMDB_DESCRIPTION:
        plot = movie.get('plot')
        if plot and len(plot) > 0:
            plot = plot[0]
    else:
        plot = movie.get('plot outline')
    if plot and len(plot) > 800:
        plot = plot[0:800] + "..."

    result = {
        'title': movie.get('title'),
        'votes': movie.get('votes'),
        "aka": list_to_str(movie.get("akas")),
        "seasons": movie.get("number of seasons"),
        "box_office": movie.get('box office'),
        'localized_title': movie.get('localized title'),
        'kind': movie.get("kind"),
        "imdb_id": f"tt{movie.get('imdbID')}",
        "cast": list_to_str(movie.get("cast")),
        "runtime": list_to_str(movie.get("runtimes")),
        "countries": list_to_str(movie.get("countries")),
        "certificates": list_to_str(movie.get("certificates")),
        "languages": list_to_str(movie.get("languages")),
        "director": list_to_str(movie.get("director")),
        "writer":list_to_str(movie.get("writer")),
        "producer":list_to_str(movie.get("producer")),
        "composer":list_to_str(movie.get("composer")) ,
        "cinematographer":list_to_str(movie.get("cinematographer")),
        "music_team": list_to_str(movie.get("music department")),
        "distributors": list_to_str(movie.get("distributors")),
        'release_date': date,
        'year': movie.get('year'),
        'genres': list_to_str(movie.get("genres")),
        'poster': movie.get('full-size cover url'),
        'plot': plot,
        'rating': str(movie.get("rating")),
        'url':f'https://www.imdb.com/title/tt{movieid}'
    }
    temp.POSTER_CACHE[cache_key] = result
    temp.POSTER_CACHE[('id', str(movieid), False, None)] = result
    return result

async def broadcast_messages(user_id, message):
    try:
        await message.copy(chat_id=user_id)
        return True, "Success"
    except FloodWait as e:
        await asyncio.sleep(get_floodwait_seconds(e))
        return await broadcast_messages(user_id, message)
    except InputUserDeactivated:
        await db.delete_user(int(user_id))
        logging.info(f"{user_id}-Removed from Database, since deleted account.")
        return False, "Deleted"
    except UserIsBlocked:
        logging.info(f"{user_id} -Blocked the bot.")
        return False, "Blocked"
    except PeerIdInvalid:
        await db.delete_user(int(user_id))
        logging.info(f"{user_id} - PeerIdInvalid")
        return False, "Error"
    except Exception as e:
        return False, "Error"

async def broadcast_messages_group(chat_id, message):
    try:
        kd = await message.copy(chat_id=chat_id)
        try:
            await kd.pin()
        except:
            pass
        return True, "Succes"
    except FloodWait as e:
        await asyncio.sleep(get_floodwait_seconds(e))
        return await broadcast_messages_group(chat_id, message)
    except Exception as e:
        return False, "Error"

async def search_gagala(text):
    from bs4 import BeautifulSoup
    usr_agent = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/61.0.3163.100 Safari/537.36'
    }
    text = text.replace(" ", '+')
    url = f'https://www.google.com/search?q={text}'
    async with aiohttp.ClientSession(headers=usr_agent) as session:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
            response.raise_for_status()
            html = await response.text()
    soup = BeautifulSoup(html, 'html.parser')
    titles = soup.find_all('h3')
    return [title.getText() for title in titles]


async def get_settings(group_id):
    settings = temp.SETTINGS.get(group_id)
    if not settings:
        settings = await db.get_settings(group_id)
        temp.SETTINGS[group_id] = settings
    return settings
    
async def save_group_settings(group_id, key, value):
    current = await get_settings(group_id)
    current[key] = value
    temp.SETTINGS[group_id] = current
    await db.update_settings(group_id, current)
    
def get_size(size):
    """Get size in readable format"""

    units = ["Bytes", "KB", "MB", "GB", "TB", "PB", "EB"]
    size = float(size)
    i = 0
    while size >= 1024.0 and i < len(units):
        i += 1
        size /= 1024.0
    return "%.2f %s" % (size, units[i])

def split_list(l, n):
    for i in range(0, len(l), n):
        yield l[i:i + n]  

def get_file_id(msg: Message):
    if msg.media:
        for message_type in (
            "photo",
            "animation",
            "audio",
            "document",
            "video",
            "video_note",
            "voice",
            "sticker"
        ):
            obj = getattr(msg, message_type)
            if obj:
                setattr(obj, "message_type", message_type)
                return obj

def extract_user(message: Message) -> Union[int, str]:
    """extracts the user from a message"""
    user_id = None
    user_first_name = None
    if message.reply_to_message:
        user_id = message.reply_to_message.from_user.id
        user_first_name = message.reply_to_message.from_user.first_name

    elif len(message.command) > 1:
        if (
            len(message.entities) > 1 and
            message.entities[1].type == enums.MessageEntityType.TEXT_MENTION
        ):
           
            required_entity = message.entities[1]
            user_id = required_entity.user.id
            user_first_name = required_entity.user.first_name
        else:
            user_id = message.command[1]
            # don't want to make a request -_-
            user_first_name = user_id
        try:
            user_id = int(user_id)
        except ValueError:
            pass
    else:
        user_id = message.from_user.id
        user_first_name = message.from_user.first_name
    return (user_id, user_first_name)

def list_to_str(k):
    if not k:
        return "N/A"
    elif len(k) == 1:
        return str(k[0])
    elif MAX_LIST_ELM:
        k = k[:int(MAX_LIST_ELM)]
        return ' '.join(f'{elem}, ' for elem in k)
    else:
        return ' '.join(f'{elem}, ' for elem in k)

def last_online(from_user):
    time = ""
    if from_user.is_bot:
        time += "🤖 Bot :("
    elif from_user.status == enums.UserStatus.RECENTLY:
        time += "Recently"
    elif from_user.status == enums.UserStatus.LAST_WEEK:
        time += "Within the last week"
    elif from_user.status == enums.UserStatus.LAST_MONTH:
        time += "Within the last month"
    elif from_user.status == enums.UserStatus.LONG_AGO:
        time += "A long time ago :("
    elif from_user.status == enums.UserStatus.ONLINE:
        time += "Currently Online"
    elif from_user.status == enums.UserStatus.OFFLINE:
        time += from_user.last_online_date.strftime("%a, %d %b %Y, %H:%M:%S")
    return time


def split_quotes(text: str) -> List:
    if not any(text.startswith(char) for char in START_CHAR):
        return text.split(None, 1)
    counter = 1  # ignore first char -> is some kind of quote
    while counter < len(text):
        if text[counter] == "\\":
            counter += 1
        elif text[counter] == text[0] or (text[0] == SMART_OPEN and text[counter] == SMART_CLOSE):
            break
        counter += 1
    else:
        return text.split(None, 1)

    # 1 to avoid starting quote, and counter is exclusive so avoids ending
    key = remove_escapes(text[1:counter].strip())
    # index will be in range, or `else` would have been executed and returned
    rest = text[counter + 1:].strip()
    if not key:
        key = text[0] + text[0]
    return list(filter(None, [key, rest]))

def gfilterparser(text, keyword):
    if "buttonalert" in text:
        text = (text.replace("\n", "\\n").replace("\t", "\\t"))
    buttons = []
    note_data = ""
    prev = 0
    i = 0
    alerts = []
    for match in BTN_URL_REGEX.finditer(text):
        # Check if btnurl is escaped
        n_escapes = 0
        to_check = match.start(1) - 1
        while to_check > 0 and text[to_check] == "\\":
            n_escapes += 1
            to_check -= 1

        # if even, not escaped -> create button
        if n_escapes % 2 == 0:
            note_data += text[prev:match.start(1)]
            prev = match.end(1)
            if match.group(3) == "buttonalert":
                # create a thruple with button label, url, and newline status
                if bool(match.group(5)) and buttons:
                    buttons[-1].append(InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"gfilteralert:{i}:{keyword}"
                    ))
                else:
                    buttons.append([InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"gfilteralert:{i}:{keyword}"
                    )])
                i += 1
                alerts.append(match.group(4))
            elif bool(match.group(5)) and buttons:
                buttons[-1].append(InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                ))
            else:
                buttons.append([InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                )])

        else:
            note_data += text[prev:to_check]
            prev = match.start(1) - 1
    else:
        note_data += text[prev:]

    try:
        return note_data, buttons, alerts
    except:
        return note_data, buttons, None

def parser(text, keyword):
    if "buttonalert" in text:
        text = (text.replace("\n", "\\n").replace("\t", "\\t"))
    buttons = []
    note_data = ""
    prev = 0
    i = 0
    alerts = []
    for match in BTN_URL_REGEX.finditer(text):
        # Check if btnurl is escaped
        n_escapes = 0
        to_check = match.start(1) - 1
        while to_check > 0 and text[to_check] == "\\":
            n_escapes += 1
            to_check -= 1

        # if even, not escaped -> create button
        if n_escapes % 2 == 0:
            note_data += text[prev:match.start(1)]
            prev = match.end(1)
            if match.group(3) == "buttonalert":
                # create a thruple with button label, url, and newline status
                if bool(match.group(5)) and buttons:
                    buttons[-1].append(InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"alertmessage:{i}:{keyword}"
                    ))
                else:
                    buttons.append([InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"alertmessage:{i}:{keyword}"
                    )])
                i += 1
                alerts.append(match.group(4))
            elif bool(match.group(5)) and buttons:
                buttons[-1].append(InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                ))
            else:
                buttons.append([InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                )])

        else:
            note_data += text[prev:to_check]
            prev = match.start(1) - 1
    else:
        note_data += text[prev:]

    try:
        return note_data, buttons, alerts
    except:
        return note_data, buttons, None

def remove_escapes(text: str) -> str:
    res = ""
    is_escaped = False
    for counter in range(len(text)):
        if is_escaped:
            res += text[counter]
            is_escaped = False
        elif text[counter] == "\\":
            is_escaped = True
        else:
            res += text[counter]
    return res

async def send_react(chat_info, message):
    available_reactions = chat_info.available_reactions
    
    full_emoji_set = {
        "🙏",
        "🤗",
        "👾",
        "🤝",
        "🎉",
        "🌚",
        "👨‍💻",
        "😎",
        "😇",
        "🕊",
        "💘",
        "🔥",
        "🥰",
        "🗿",
        "❤️‍🔥",
        "🍾",
        "🎃",
        "👻",
        "🏆",
        "☃️",
        "💯",
        "⚡",
        "🙈",
        "😘",
        "🤩",
        "😍",
    }
    if available_reactions:
        if getattr(available_reactions, "all_are_enabled", False):
            emojis = full_emoji_set
        else:
            emojis = {
                reaction.emoji for reaction in available_reactions.reactions
            }
        await message.react(choice(list(emojis)), big=True)

async def get_verify_status(user_id):
    verify = await db.get_verify_status(user_id)
    return verify

async def update_verify_status(user_id, verify_token="", is_verified=False, verified_time=0, link=""):
    await db.update_verify_status(user_id, {
        'verify_token': verify_token,
        'is_verified': is_verified,
        'verified_time': verified_time,
        'link': link,
    })
    

async def get_shortlink(url, api, link):
    cache_key = (url, api)
    shortzy = _shortzy_cache.get(cache_key)
    if shortzy is None:
        shortzy = Shortzy(api_key=api, base_site=url)
        _shortzy_cache[cache_key] = shortzy
    return await shortzy.convert(link)

def get_readable_time(seconds):
    periods = [('day', 86400), ('hours', 3600), ('mins', 60), ('secs', 1)]
    result = ''
    for period_name, period_seconds in periods:
        if seconds >= period_seconds:
            period_value, seconds = divmod(seconds, period_seconds)
            result += f'{int(period_value)}{period_name}'
    return result

def _record_update_key(key):
    if key in update_list:
        update_list.move_to_end(key)
        return False
    if len(update_list) >= _UPDATE_LIST_MAX:
        update_list.popitem(last=False)
    update_list[key] = True
    return True

async def add_chnl_message(file_name):
    for pat in CHNL_PATTERNS:
        match = pat.match(file_name)
        if match:
            movie_name = match.group(1)
            year = match.group(2) if len(match.groups()) > 1 else None
            mov_name = file_name.lower()
            list1 = [lang.capitalize() for lang in LANGUAGE_KEYWORDS if lang in mov_name]
            key = (movie_name, list1[0] if list1 else 'No Lang')
            if not _record_update_key(key):
                return None, None, None
            return movie_name, year, (list1 if list1 else None)
    return None, None, None

def humanbytes(size):
    if not size:
        return ""
    power = 2**10
    n = 0
    Dic_powerN = {0: ' ', 1: 'Ki', 2: 'Mi', 3: 'Gi', 4: 'Ti'}
    while size > power:
        size /= power
        n += 1
    return str(round(size, 2)) + " " + Dic_powerN[n] + 'B'

async def send_all(bot, userid, files, ident):
    for file in files:
        f_caption = file.caption
        title = file.file_name
        size = get_size(file.file_size)
        if CUSTOM_FILE_CAPTION:
            try:
                f_caption = CUSTOM_FILE_CAPTION.format(file_name='' if title is None else title,
                                                        file_size='' if size is None else size,
                                                        file_caption='' if f_caption is None else f_caption)
            except Exception as e:
                print(e)
                f_caption = f_caption
        if f_caption is None:
            f_caption = f"{title}"
        try:
            await bot.send_cached_media(
                chat_id=userid,
                file_id=file.file_id,
                caption=f_caption,
                protect_content=True if ident == "filep" else False,
                reply_markup=InlineKeyboardMarkup( [ [ InlineKeyboardButton('⚔️ 𝖯𝖨𝖱𝖮 𝖴𝖯𝖣𝖠𝖳𝖤𝖲 ⚔️', url="https://t.me/piroxbots") ] ] ))
        except FloodWait as e:
            await asyncio.sleep(get_floodwait_seconds(e))
            await bot.send_cached_media(
                chat_id=userid,
                file_id=file.file_id,
                caption=f_caption,
                protect_content=True if ident == "filep" else False,
                reply_markup=InlineKeyboardMarkup( [ [ InlineKeyboardButton('⚔️ 𝖯𝖨𝖱𝖮 𝖴𝖯𝖣𝖠𝖳𝖤𝖲 ⚔️', url="https://t.me/piroxbots") ] ] ))
