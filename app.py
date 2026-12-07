"""
Помощник Вадима для поиска клиентов в Telegram.

Две части в одной программе:
  1. Запасной аккаунт Telegram читает чаты города и ищет ключевые слова.
  2. Личный бот присылает найденные запросы на основной аккаунт и даёт
     кнопками менять скрипты, чаты, слова, города и автоответ.

Запуск:
  python app.py setup   — первая настройка (ключи + вход в запасной аккаунт)
  python app.py         — обычная работа
"""

import asyncio
import html
from urllib.parse import quote
import json
import logging
import os
import random
import re
import sys
import time
import unicodedata
from pathlib import Path

from telethon import Button, TelegramClient, events
from telethon.errors import FloodWaitError, UserAlreadyParticipantError
from telethon.tl.functions.channels import GetParticipantRequest, JoinChannelRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.types import Channel, ChatInviteAlready, InputPeerSelf, User
from telethon.utils import get_display_name, get_peer_id

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
MEDIA = DATA / "media"
STATE_FILE = DATA / "state.json"
DEFAULTS_FILE = BASE / "defaults.json"
ENV_FILE = BASE / ".env"

ROLE_SHORT = {"barber": "барбер", "colorist": "колорист", "hairdresser": "парикмахер"}
ROLES = {"barber": "💈 Барбер", "colorist": "🎨 Колорист", "hairdresser": "✂️ Парикмахер"}

# Автоответ: строгие лимиты, чтобы запасной аккаунт не заблокировали
AUTO_MAX_PER_HOUR = 3
AUTO_MAX_PER_DAY = 10
AUTO_DELAY = (60, 240)        # пауза перед автоответом, секунд
JOIN_DELAY = (40, 90)         # пауза между вступлениями в чаты, секунд
DUPLICATE_WINDOW = 6 * 3600   # одинаковый текст от того же человека не присылать повторно
KEEP_REQUESTS = 500
POLL_EVERY = 180              # проверять чаты каждые 3 минуты
HEALTH_EVERY = 6 * 3600       # проверять доступ к чатам каждые 6 часов
HISTORY_HOURS = 24            # кнопка «проверить последние 24 часа»
HISTORY_MAX_PER_CHAT = 3000

KEYWORDS_V4 = {
    "barber": ["барбер", "мужск стрижк", "мужскую стрижк", "бород", "фейд", "андеркат", "кроп",
               "под машинк", "бритье", "barber", "beard", "fade", "men's haircut"],
    "colorist": ["окрас", "покрас", "сложное окрашивание", "колорист", "мелир", "балаяж", "шатуш", "блонд",
                 "тотал блонд", "осветл", "тонир", "airtouch", "аиртач", "эйртач", "седин", "цвет волос",
                 "hair color", "hair colour", "hair dye", "balayage", "bleach", "blonde", "total blonde"],
    "hairdresser": ["парикмахер", "стрижк", "подстричь", "постричь", "стричь", "подровнять", "кончик", "укладк",
                    "каре", "челк", "прическ", "кератин", "ботокс для волос", "hairdresser", "hairstylist",
                    "haircut", "hair salon"],
}
STOP_V4 = ["продам", "сдаю", "аренда", "вакансия", "ищу работу", "предлагаю услуги", "ищу модель", "приглашаю на"]
REMOVE_V4 = ["highlights", "mens haircut"]

log = logging.getLogger("helper")


# ================================================================ данные

def load_env():
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


class Store:
    def __init__(self):
        DATA.mkdir(exist_ok=True)
        MEDIA.mkdir(exist_ok=True)
        src = STATE_FILE if STATE_FILE.exists() else DEFAULTS_FILE
        self.s = json.loads(src.read_text(encoding="utf-8"))
        for k, v in {
            "owner_id": None, "auto_reply": False, "paused": False, "requests": [],
            "next_id": 1, "replied_users": [], "auto_log": [], "await": None, "contacted": {},
            "spare_copies": True, "general_template": None, "kw_version": 0,
        }.items():
            self.s.setdefault(k, v)
        if self.s["kw_version"] < 4:
            self.migrate_keywords_v4()
        for role in ROLES:
            self.s["scripts"].setdefault(role, [])
        self.save()

    def migrate_keywords_v4(self):
        """Обновляет слова: убирает вьетнамские и highlights, добавляет новые. Слова Вадима сохраняются."""
        def is_vietnamese(w):
            return any(ord(ch) > 127 and not ("\u0400" <= ch <= "\u04ff") for ch in w)
        for city in self.s["cities"].values():
            kw = city.setdefault("keywords", {})
            for role, new in KEYWORDS_V4.items():
                words = [w for w in kw.get(role, []) if not is_vietnamese(w) and w not in REMOVE_V4]
                for w in new:
                    if w not in words:
                        words.append(w)
                kw[role] = words
            stop = city.setdefault("stop_words", [])
            for w in STOP_V4:
                if w not in stop:
                    stop.append(w)
        self.s["kw_version"] = 4

    def save(self):
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)

    def __getitem__(self, k):
        return self.s[k]

    def __setitem__(self, k, v):
        self.s[k] = v

    def get(self, k, default=None):
        return self.s.get(k, default)

    @property
    def city(self):
        return self.s["cities"][self.s["active_city"]]

    def pending(self):
        return [r for r in self.s["requests"] if r["status"] == "new"]

    def request(self, rid):
        return next((r for r in self.s["requests"] if r["id"] == rid), None)


# ================================================================ поиск слов

def normalize(text):
    text = unicodedata.normalize("NFC", (text or "").lower()).replace("ё", "е")
    return re.sub(r"\s+", " ", text)


def find_roles(text, keywords):
    t = normalize(text)
    found = {}
    for role, words in keywords.items():
        hits = [w for w in words if normalize(w) and normalize(w) in t]
        if hits:
            found[role] = hits
    return found


def is_excluded(text, stop_words):
    t = normalize(text)
    return any(normalize(w) and normalize(w) in t for w in stop_words)


def split_words(text):
    return [w.strip().lower() for w in re.split(r"[,\n;]+", text or "") if w.strip()]


def message_link(chat, msg_id):
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{msg_id}"
    return f"https://t.me/c/{str(get_peer_id(chat)).removeprefix('-100')}/{msg_id}"


def parse_link(link):
    """'@name', 't.me/name', 'https://t.me/+hash' -> ('public', name) | ('invite', hash)"""
    x = link.strip()
    x = re.sub(r"^https?://", "", x)
    x = re.sub(r"^(www\.)?(t|telegram)\.me/", "", x)
    x = x.lstrip("@").strip("/")
    if x.startswith("+"):
        return "invite", x[1:]
    if x.startswith("joinchat/"):
        return "invite", x.split("/", 1)[1]
    return "public", x.split("/")[0]


# ================================================================ программа

class Helper:
    def __init__(self, user, bot, store, owner_username):
        self.user = user          # запасной аккаунт
        self.bot = bot            # личный бот
        self.st = store
        self.owner_username = owner_username.lstrip("@").lower()
        self.recent = {}          # защита от дублей
        self.join_queue = asyncio.Queue()
        self.queued = set()
        self.seen = set()
        self.process_lock = asyncio.Lock()
        self.forward_lock = asyncio.Lock()
        self.forward_wait = None
        self.bot_username = None
        self.scanning = False
        self.me_id = None

    # ---------------------------------------------------------- вступление в чаты

    async def join_chat(self, chat):
        """Находит чат и вступает в него с запасного аккаунта. Меняет chat на месте."""
        kind, value = parse_link(chat["link"])
        try:
            if kind == "invite":
                info = await self.user(CheckChatInviteRequest(value))
                if isinstance(info, ChatInviteAlready):
                    entity = info.chat
                else:
                    upd = await self.user(ImportChatInviteRequest(value))
                    entity = upd.chats[0]
            else:
                entity = await self.user.get_entity(value)
                try:
                    await self.user(JoinChannelRequest(entity))
                except UserAlreadyParticipantError:
                    pass
            chat["peer_id"] = get_peer_id(entity)
            chat["title"] = get_display_name(entity)
            chat["status"] = "ok"
            chat.pop("error", None)
        except UserAlreadyParticipantError:
            chat["status"] = "ok"
        except FloodWaitError as e:
            chat["status"] = "wait"
            chat["error"] = f"Telegram просит подождать {e.seconds // 60 + 1} мин."
            self.st.save()
            await asyncio.sleep(e.seconds + 5)
            return await self.join_chat(chat)
        except Exception as e:
            chat["status"] = "error"
            chat["error"] = str(e)[:200]
        self.st.save()
        return chat["status"] == "ok"

    async def join_worker(self):
        """Вступает в чаты по одному, с паузами, чтобы не выглядеть как спам-бот."""
        while True:
            chat = await self.join_queue.get()
            self.queued.discard(id(chat))
            if chat.get("status") == "ok":
                continue
            ok = await self.join_chat(chat)
            if self.st["owner_id"]:
                name = chat.get("title") or chat["link"]
                text = f"✅ Слежу за чатом «{name}»" if ok else f"⚠️ Не получилось вступить в {chat['link']}: {chat.get('error', '')}"
                await self.bot.send_message(self.st["owner_id"], text)
            await asyncio.sleep(random.randint(*JOIN_DELAY))

    def queue_unjoined(self):
        # чаты с ❌ сами не трогаем: вступить заново можно кнопкой
        for chat in self.st.city["chats"]:
            if chat.get("status") not in ("lost", "error"):
                self.enqueue(chat)
        self.st.save()

    def enqueue(self, chat):
        if chat.get("status") != "ok" and id(chat) not in self.queued:
            chat["status"] = "queued"
            self.queued.add(id(chat))
            self.join_queue.put_nowait(chat)

    # ---------------------------------------------------------- новые сообщения в чатах

    async def on_chat_message(self, event):
        """Новое или отредактированное сообщение в чате (живое обновление от Telegram)."""
        if event.is_private:
            return
        await self.process_message(event.message)

    def watched_chat(self, peer_id):
        return next((c for c in self.st.city["chats"] if c.get("peer_id") == peer_id), None)

    async def process_message(self, msg):
        """Проверяет одно сообщение чата и, если оно подходит, создаёт запрос."""
        async with self.process_lock:
            st = self.st
            if st["paused"] or not st["owner_id"]:
                return
            watched = self.watched_chat(msg.chat_id)
            if watched is None:
                return
            if msg.id > watched.get("last_id", 0):
                watched["last_id"] = msg.id
            key_msg = (msg.chat_id, msg.id)
            if key_msg in self.seen:
                return
            text = msg.raw_text
            city = st.city
            if not text or is_excluded(text, city.get("stop_words", [])):
                return
            found = find_roles(text, city["keywords"])
            if not found:
                return
            self.seen.add(key_msg)
            sender = await msg.get_sender()
            if sender is None or getattr(sender, "bot", False):
                return
            if self.me_id is None:
                self.me_id = (await self.user.get_me()).id
            if sender.id in (self.me_id, st["owner_id"]):
                return
            chat = await msg.get_chat()
            link = message_link(chat, msg.id)
            if any(r.get("link") == link for r in st["requests"]):
                return

            key = (sender.id, normalize(text)[:200])
            now = time.time()
            self.recent = {k: t for k, t in self.recent.items() if now - t < DUPLICATE_WINDOW}
            if key in self.recent:
                return
            self.recent[key] = now

            info = await self.author_info(msg, sender)
            roles = sorted(found, key=lambda r: -len(found[r]))  # роль с наибольшим числом совпадений
            req = {
                "id": st["next_id"],
                "status": "new",
                "ts": int(now),
                "msg_ts": int(msg.date.timestamp()) if msg.date else int(now),
                "city": st["active_city"],
                "role": roles[0],
                "roles": roles,
                "words": sum(found.values(), []),
                "chat": get_display_name(chat),
                "author": get_display_name(sender) or "без имени",
                "author_username": info["usernames"][0] if info["usernames"] else None,
                "author_usernames": info["usernames"],
                "author_about": info["about"],
                "author_id": sender.id,
                "author_is_user": isinstance(sender, User),
                "link": link,
                "text": text[:1500],
                "card": None,
                "extra": [],
            }
            st["next_id"] += 1
            st["requests"].append(req)
            st["requests"] = st["requests"][-KEEP_REQUESTS:]
            st.save()
        await self.send_card(req)
        await self.forward_original(req, msg)
        await self.spare_copy(req, msg)
        if self.auto_reply_allowed(sender.id):
            asyncio.create_task(self.auto_reply(req, sender))

    # ---------------------------------------------------------- пересылка оригинала

    async def forward_original(self, req, msg):
        """Пересылает оригинал под карточку: запасной аккаунт -> бот -> основной аккаунт.
        В пересылке имя автора кликабельно, если он не запретил это в настройках."""
        if not self.bot_username:
            return
        async with self.forward_lock:
            loop = asyncio.get_running_loop()
            self.forward_wait = loop.create_future()
            try:
                await self.user.forward_messages(self.bot_username, msg)
                fwd = await asyncio.wait_for(self.forward_wait, timeout=20)
                out = await self.bot.forward_messages(self.st["owner_id"], fwd)
                req["extra"] = req.get("extra", []) + [out.id]
                self.st.save()
            except Exception as e:
                log.info("Оригинал запроса №%s не переслан: %s", req["id"], e)
            finally:
                self.forward_wait = None

    async def spare_copy(self, req, msg):
        """Копия запроса в «Избранное» запасного аккаунта: оригинал, ссылка, общий шаблон."""
        if not self.st.get("spare_copies", True):
            return
        e = html.escape
        names = req.get("author_usernames") or []
        template = self.general_template()
        lines = [
            f"🔔 <b>Запрос №{req['id']}</b> · {e(', '.join(ROLE_SHORT[r] for r in req.get('roles', [req['role']])))}",
            f"Чат: {e(req['chat'])}",
            f"От: {e(req['author'])}" + (f" · <code>@{e(names[0])}</code>" if names else " · ника нет"),
            f'<a href="{req["link"]}">🔗 Открыть сообщение в чате</a>',
        ]
        if names:
            lines.append(f'<a href="https://t.me/{names[0]}?text={quote(template)}">✍️ Открыть личку с шаблоном</a>')
        lines.append("\nШаблон ниже: нажмите на него, чтобы скопировать. Отправляйте сами, после проверки.")
        try:
            try:
                await self.user.forward_messages("me", msg)
            except Exception as ex:
                log.info("Оригинал в Избранное не переслан: %s", ex)
            await self.user.send_message("me", "\n".join(lines), parse_mode="html", link_preview=False)
            await self.user.send_message("me", f"<code>{e(template)}</code>", parse_mode="html")
        except Exception as ex:
            log.info("Копия запроса №%s в Избранное не отправлена: %s", req["id"], ex)

    def general_template(self):
        t = self.st.get("general_template")
        if t:
            return t
        return f"Здравствуйте! Увидел, что вы ищете мастера. Рекомендую: @{self.owner_username}"

    # ---------------------------------------------------------- проверка чатов вручную

    # ---------------------------------------------------------- доступ к чатам

    ACCESS_ERRORS = {
        "ChannelPrivateError": "запасной аккаунт удалили или забанили, или чат стал закрытым",
        "UserNotParticipantError": "запасного аккаунта больше нет в участниках",
        "UserBannedInChannelError": "запасной аккаунт забанили в чате",
        "ChatForbiddenError": "нет доступа к чату",
        "ChannelInvalidError": "чат удалён или ссылка неверна",
        "ChatIdInvalidError": "чат не найден",
        "PeerIdInvalidError": "чат не найден",
        "InviteHashExpiredError": "ссылка-приглашение устарела",
        "UsernameNotOccupiedError": "чат с таким именем не существует",
        "UsernameInvalidError": "чат с таким именем не существует",
    }

    def access_reason(self, exc):
        return self.ACCESS_ERRORS.get(type(exc).__name__)

    async def mark_lost(self, chat, reason):
        """Чат перестал работать: ставим ❌ и сообщаем один раз."""
        was_ok = chat.get("status") == "ok"
        chat["status"] = "lost"
        chat["error"] = reason
        chat["checked"] = int(time.time())
        self.st.save()
        if was_ok and self.st["owner_id"]:
            key = self.chat_key(chat)
            await self.bot.send_message(
                self.st["owner_id"],
                f"❌ Чат «{chat.get('title') or chat['link']}» перестал работать: {reason}.\n"
                "Поиск в нём не идёт. Можно вступить в него снова или убрать из списка.",
                buttons=[[Button.inline("🔄 Вступить заново", f"cj:{key}".encode()),
                          Button.inline("🗑 Убрать", f"cd:{key}".encode())]])

    async def check_chat(self, chat):
        """Проверяет, что запасной аккаунт всё ещё в чате и может его читать. True — всё хорошо."""
        if not chat.get("peer_id"):
            return False
        try:
            entity = await self.user.get_entity(chat["peer_id"])
            if isinstance(entity, Channel):
                if getattr(entity, "left", False):
                    raise type("UserNotParticipantError", (Exception,), {})()
                await self.user(GetParticipantRequest(entity, InputPeerSelf()))
            elif getattr(entity, "left", False) or getattr(entity, "deactivated", False):
                raise type("ChatForbiddenError", (Exception,), {})()
            await self.user.get_messages(entity, limit=1)
        except FloodWaitError as e:
            await asyncio.sleep(e.seconds + 5)
            return chat.get("status") == "ok"
        except Exception as e:
            reason = self.access_reason(e)
            if reason:
                await self.mark_lost(chat, reason)
                return False
            log.info("Проверка доступа %s: %s", chat.get("title") or chat["link"], e)
            return chat.get("status") == "ok"   # сбой сети и т.п. — статус не меняем
        if chat.get("status") != "ok":
            chat.pop("error", None)
        chat["status"] = "ok"
        chat["checked"] = int(time.time())
        self.st.save()
        return True

    async def check_all_chats(self):
        ok = bad = 0
        for chat in list(self.st.city["chats"]):
            if chat.get("status") in ("queued", "wait"):
                continue
            if not chat.get("peer_id"):
                bad += 1
                continue
            if await self.check_chat(chat):
                ok += 1
            else:
                bad += 1
            await asyncio.sleep(random.randint(3, 8))
        return ok, bad

    async def health_worker(self):
        """При запуске и потом каждые 6 часов проверяет доступ ко всем чатам."""
        await asyncio.sleep(90)
        while True:
            if self.st["owner_id"]:
                try:
                    await self.check_all_chats()
                except Exception as e:
                    log.info("Проверка чатов: %s", e)
            await asyncio.sleep(HEALTH_EVERY)

    def chat_key(self, chat):
        """Короткий постоянный ключ чата для кнопок (не зависит от места в списке)."""
        kind, value = parse_link(chat["link"])
        return (("+" if kind == "invite" else "") + value)[:50]

    def find_chat(self, key):
        return next((c for c in self.st.city["chats"] if self.chat_key(c) == key), None)

    async def poll_worker(self):
        """Каждые 3 минуты сама проверяет новые сообщения в чатах (Telegram присылает не всё)."""
        while True:
            await asyncio.sleep(POLL_EVERY)
            if self.st["paused"] or not self.st["owner_id"]:
                continue
            for chat in list(self.st.city["chats"]):
                if chat.get("status") != "ok" or not chat.get("peer_id"):
                    continue
                try:
                    last = chat.get("last_id")
                    if not last:
                        latest = await self.user.get_messages(chat["peer_id"], limit=1)
                        chat["last_id"] = latest[0].id if latest else 0
                        continue
                    msgs = await self.user.get_messages(chat["peer_id"], min_id=last, limit=200)
                    for m in reversed(msgs):
                        await self.process_message(m)
                        chat["last_id"] = max(chat.get("last_id", 0), m.id)
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 5)
                except Exception as e:
                    reason = self.access_reason(e)
                    if reason:
                        await self.mark_lost(chat, reason)
                    else:
                        log.info("Проверка чата %s: %s", chat.get("title") or chat["link"], e)
                await asyncio.sleep(2)
            self.st.save()

    async def scan_history(self):
        """Кнопка «Проверить последние 24 часа»."""
        if self.scanning:
            return "Проверка уже идёт, подождите."
        self.scanning = True
        before = self.st["next_id"]
        cutoff = time.time() - HISTORY_HOURS * 3600
        try:
            for chat in list(self.st.city["chats"]):
                if chat.get("status") != "ok" or not chat.get("peer_id"):
                    continue
                try:
                    n = 0
                    async for m in self.user.iter_messages(chat["peer_id"], limit=HISTORY_MAX_PER_CHAT):
                        if m.date and m.date.timestamp() < cutoff:
                            break
                        n += 1
                        await self.process_message(m)
                except Exception as e:
                    reason = self.access_reason(e)
                    if reason:
                        await self.mark_lost(chat, reason)
                    else:
                        log.info("История чата %s: %s", chat.get("title") or chat["link"], e)
                await asyncio.sleep(3)
        finally:
            self.scanning = False
        return f"🔎 Проверка за {HISTORY_HOURS} ч. закончена. Новых запросов: {self.st['next_id'] - before}."

    async def author_info(self, event, sender):
        """Собирает всё, что видно в профиле автора: ники, телефон, «о себе»."""
        info = {"usernames": [], "phone": None, "about": None}

        def add_names(u):
            for name in [getattr(u, "username", None)] + [
                    x.username for x in (getattr(u, "usernames", None) or []) if getattr(x, "active", True)]:
                if name and name not in info["usernames"]:
                    info["usernames"].append(name)
            info["phone"] = info["phone"] or getattr(u, "phone", None)

        add_names(sender)
        if not isinstance(sender, User):
            return info
        try:
            full = await self.user(GetFullUserRequest(await event.get_input_sender()))
            info["about"] = (full.full_user.about or "").strip() or None
            for u in full.users:
                if u.id == sender.id:
                    add_names(u)
        except Exception as e:
            log.info("Профиль %s не открылся: %s", sender.id, e)
        return info

    # ---------------------------------------------------------- карточка запроса

    def first_script_text(self, role):
        for sc in self.st["scripts"].get(role, []):
            if sc.get("text"):
                return sc["text"]
        return ""

    def card(self, req, prefill=True):
        e = html.escape
        uid = req["author_id"]
        names = req.get("author_usernames") or ([req["author_username"]] if req.get("author_username") else [])
        if names:
            name_link = f'<a href="https://t.me/{names[0]}">{e(req["author"])}</a>'
        elif req.get("author_is_user", True):
            name_link = e(req["author"])
        else:
            name_link = e(req["author"])

        lines = [
            f"🔔 <b>Запрос №{req['id']} · {e(' / '.join(ROLES[r] for r in req.get('roles', [req['role']])))}</b>",
            f"Чат: {e(req['chat'])}",
            "",
            f"👤 От: {name_link}",
        ]
        if names:
            lines.append("Ник: " + ", ".join(f"<code>@{e(n)}</code>" for n in names) + "  (нажмите, чтобы скопировать)")
        else:
            lines.append("Ника нет. Нажмите на имя в пересланном сообщении ниже или ответьте в чате.")
        if req.get("author_about"):
            lines.append(f"О себе: {e(req['author_about'][:300])}")
        seen = self.st["contacted"].get(str(uid))
        if seen:
            days = int((time.time() - seen) // 86400)
            when = "сегодня" if days == 0 else ("вчера" if days == 1 else f"{days} дн. назад")
            lines.append(f"⚠️ <b>Вы уже писали этому человеку ({when}).</b>")
        lines += [
            "",
            f"Слова: {e(', '.join(req['words']))}",
            f"«{e(req['text'][:900])}»",
            "",
            f"📥 Новых запросов: {len(self.st.pending())}",
        ]

        rid = req["id"]
        buttons = []
        if names and prefill:
            row = []
            for role in ROLES:
                text = self.first_script_text(role)
                url = f"https://t.me/{names[0]}" + (f"?text={quote(text)}" if text else "")
                row.append(Button.url(f"✍️ {ROLE_SHORT[role].capitalize()}", url))
            buttons.append(row)
        buttons.append([Button.inline(f"📋 {ROLE_SHORT[role].capitalize()}", f"r:{rid}:{role}".encode()) for role in ROLES])
        row = [Button.url("🔗 Открыть в чате", req["link"])]
        if names:
            row.append(Button.url("👤 Профиль", f"https://t.me/{names[0]}"))
        buttons.append(row)
        buttons.append([
            Button.inline("✅ Ответил", f"done:{rid}".encode()),
            Button.inline("❌ Отклонить", f"rej:{rid}".encode()),
        ])
        if names and prefill:
            lines.append("✍️ — открыть личку, скрипт уже в поле ввода · 📋 — прислать все скрипты роли сюда")
        else:
            lines.append("📋 — прислать скрипты роли сюда, чтобы скопировать")
        return "\n".join(lines), buttons

    async def send_card(self, req):
        owner = self.st["owner_id"]
        msg = None
        for prefill, mode in ((True, "html"), (False, "html")):
            text, buttons = self.card(req, prefill=prefill)
            try:
                msg = await self.bot.send_message(owner, text, buttons=buttons, link_preview=False, parse_mode=mode)
                break
            except Exception as ex:
                log.info("Карточка не отправилась (prefill=%s): %s", prefill, ex)
        if msg is None:  # запасной вариант: без ссылок в тексте
            text, buttons = self.card(req, prefill=False)
            text = re.sub(r"<[^>]+>", "", text)
            msg = await self.bot.send_message(owner, html.unescape(text), buttons=buttons, link_preview=False)
        req["card"] = msg.id
        self.st.save()

    async def send_scripts(self, role, to=None, via=None):
        """Присылает скрипты роли. Возвращает id отправленных сообщений."""
        via = via or self.bot
        to = to or self.st["owner_id"]
        ids = []
        for sc in self.st["scripts"].get(role, []):
            photo = sc.get("photo")
            if photo and (MEDIA / photo).exists():
                m = await via.send_file(to, MEDIA / photo, caption=sc.get("text") or None)
            else:
                m = await via.send_message(to, sc.get("text") or "(пусто)", link_preview=False)
            ids.append(m.id)
        return ids

    async def close_request(self, req, status):
        req["status"] = status
        ids = [i for i in [req.get("card")] + req.get("extra", []) if i]
        if ids:
            try:
                await self.bot.delete_messages(self.st["owner_id"], ids)
            except Exception:
                pass
        req["extra"] = []
        self.st.save()

    # ---------------------------------------------------------- автоответ

    def auto_reply_allowed(self, user_id):
        st = self.st
        if not st["auto_reply"] or user_id in st["replied_users"] or str(user_id) in st["contacted"]:
            return False
        now = time.time()
        st["auto_log"] = [t for t in st["auto_log"] if now - t < 86400]
        hour = [t for t in st["auto_log"] if now - t < 3600]
        return len(hour) < AUTO_MAX_PER_HOUR and len(st["auto_log"]) < AUTO_MAX_PER_DAY

    async def auto_reply(self, req, sender):
        if not self.st["scripts"].get(req["role"]):
            return
        await asyncio.sleep(random.randint(*AUTO_DELAY))
        if not self.st["auto_reply"]:
            return
        try:
            await self.send_scripts(req["role"], to=sender, via=self.user)
            self.st["replied_users"].append(sender.id)
            self.st["contacted"][str(sender.id)] = int(time.time())
            self.st["auto_log"].append(time.time())
            note = f"🤖 Автоответ по запросу №{req['id']} отправлен ({req['author']})."
        except Exception as e:
            note = f"⚠️ Автоответ по запросу №{req['id']} не отправлен: {e}"
        self.st.save()
        await self.bot.send_message(self.st["owner_id"], note)

    # ---------------------------------------------------------- меню

    def menu_buttons(self):
        n = len(self.st.pending())
        return [
            [Button.text(f"📥 Запросы ({n})", resize=True), Button.text("✏️ Скрипты")],
            [Button.text("💬 Чаты"), Button.text("🔑 Слова")],
            [Button.text("🏙 Город"), Button.text("⚙️ Настройки")],
        ]

    async def show_menu(self, text="Главное меню"):
        await self.bot.send_message(self.st["owner_id"], text, buttons=self.menu_buttons())

    def status_text(self):
        st = self.st
        c = st.city
        ok = sum(1 for x in c["chats"] if x.get("status") == "ok")
        return (
            f"🏙 Город: {st['active_city']}\n"
            f"💬 Чатов: {len(c['chats'])} (работают: {ok})\n"
            f"🔑 Слов: " + ", ".join(f"{ROLES[r]} {len(c['keywords'].get(r, []))}" for r in ROLES) + "\n"
            f"📥 Новых запросов: {len(st.pending())}\n"
            f"🔎 Поиск: {'⏸ на паузе' if st['paused'] else '▶️ работает'}\n"
            f"🤖 Автоответ: {'ВКЛЮЧЁН' if st['auto_reply'] else 'выключен'}"
        )

    # экраны (текст, кнопки) ------------------------------------------------

    def scr_requests(self):
        p = self.st.pending()
        scan = [Button.inline(f"🔎 Проверить последние {HISTORY_HOURS} ч.", b"req:scan")]
        if not p:
            return "📥 Новых запросов нет.", [scan]
        lines = [f"📥 Новых запросов: {len(p)}\n"]
        for r in p[-15:]:
            lines.append(f"№{r['id']} · {ROLES[r['role']]} · {r['chat']}\n«{r['text'][:80]}»\n")
        buttons = [[Button.inline("🔄 Показать карточки заново", b"req:again")],
                   [Button.inline("🧹 Отклонить все", b"req:clear")], scan]
        return "\n".join(lines), buttons

    def scr_scripts(self):
        rows = [[Button.inline(f"{label} ({len(self.st['scripts'].get(role, []))})", f"s:{role}".encode())]
                for role, label in ROLES.items()]
        return ("✏️ Скрипты и прайсы.\nВыберите роль. Когда вы нажимаете роль в запросе, "
                "бот присылает все скрипты этой роли по порядку."), rows

    def scr_role_scripts(self, role):
        scripts = self.st["scripts"].get(role, [])
        rows = []
        for i, sc in enumerate(scripts):
            preview = (sc.get("text") or "").split("\n")[0][:40] or "(без текста)"
            rows.append([Button.inline(f"{i + 1}. {'📷 ' if sc.get('photo') else ''}{preview}", f"sv:{role}:{i}".encode())])
        rows.append([Button.inline("➕ Добавить скрипт", f"sa:{role}".encode())])
        rows.append([Button.inline("« Назад", b"s:")])
        return f"{ROLES[role]}: скриптов {len(scripts)}. Нажмите на скрипт, чтобы посмотреть или изменить.", rows

    CHAT_ICON = {"ok": "✅", "queued": "⏳", "wait": "⏳", "checking": "⏳", "error": "❌", "lost": "❌"}

    def scr_chats(self):
        c = self.st.city
        rows = [[Button.inline(f"{self.CHAT_ICON.get(x.get('status'), '⏳')} {x.get('title') or x['link']}",
                               f"c:{self.chat_key(x)}".encode())] for x in c["chats"]]
        rows.append([Button.inline("➕ Добавить чаты", b"ca"), Button.inline("🔄 Проверить все", b"call")])
        ok = sum(1 for x in c["chats"] if x.get("status") == "ok")
        bad = sum(1 for x in c["chats"] if x.get("status") in ("error", "lost"))
        return (f"💬 Чаты города {self.st['active_city']}: {len(c['chats'])}\n"
                f"✅ работает: {ok} · ❌ не работает: {bad}\n"
                "⏳ вступаю или проверяю\n\nНажмите на чат, чтобы увидеть подробности."), rows

    def scr_words(self):
        c = self.st.city
        rows = [[Button.inline(f"{label} ({len(c['keywords'].get(role, []))})", f"w:{role}".encode())]
                for role, label in ROLES.items()]
        rows.append([Button.inline(f"🚫 Исключения ({len(c.get('stop_words', []))})", b"w:stop")])
        return ("🔑 Ключевые слова города " + self.st["active_city"] + ".\n"
                "Можно писать часть слова: «стрижк» найдёт «стрижка», «стрижку».\n"
                "Исключения: если в сообщении есть такое слово, оно пропускается (реклама, объявления)."), rows

    def scr_role_words(self, role):
        c = self.st.city
        words = c.get("stop_words", []) if role == "stop" else c["keywords"].get(role, [])
        title = "🚫 Исключения" if role == "stop" else ROLES[role]
        rows = [[Button.inline("➕ Добавить", f"wa:{role}".encode()), Button.inline("➖ Убрать", f"wd:{role}".encode())],
                [Button.inline("« Назад", b"w:")]]
        return f"{title}:\n\n{', '.join(words) or '(пусто)'}", rows

    def scr_cities(self):
        rows = []
        for name, c in self.st["cities"].items():
            mark = "✅ " if name == self.st["active_city"] else ""
            rows.append([Button.inline(f"{mark}{name} · чатов {len(c['chats'])}", f"city:{name}".encode())])
        rows.append([Button.inline("➕ Новый город", b"citynew")])
        return ("🏙 Города. Нажмите, чтобы переключиться.\n"
                "У каждого города свои чаты и слова. Скрипты общие."), rows

    def scr_settings(self):
        st = self.st
        rows = [
            [Button.inline("🤖 Выключить автоответ" if st["auto_reply"] else "🤖 Включить автоответ", b"set:auto")],
            [Button.inline("▶️ Продолжить поиск" if st["paused"] else "⏸ Пауза", b"set:pause")],
            [Button.inline(("📲 Копии на запасной: вкл" if st.get("spare_copies", True) else "📲 Копии на запасной: выкл"), b"set:copies")],
            [Button.inline("📝 Шаблон для запасного аккаунта", b"set:tpl")],
        ]
        return ("⚙️ Настройки\n\n" + self.status_text() +
                "\n\n📝 Шаблон для запасного аккаунта:\n" + self.general_template()), rows

    # обработка сообщений владельца ------------------------------------------

    async def on_bot_message(self, event):
        st = self.st
        sender = await event.get_sender()
        if not event.is_private:
            return
        if st["owner_id"] is None and (getattr(sender, "username", "") or "").lower() == self.owner_username:
            st["owner_id"] = sender.id
            st.save()
            self.queue_unjoined()
            await self.show_menu("Привет! Я ваш помощник.\n\n" + self.status_text() +
                                 "\n\nСейчас по одному вступаю в чаты города, это займёт около получаса. "
                                 "Буду сообщать о каждом.")
            return
        if self.me_id and sender.id == self.me_id:
            # пересылка оригинала от запасного аккаунта
            if self.forward_wait is not None and not self.forward_wait.done():
                self.forward_wait.set_result(event.message)
            return
        if sender.id != st["owner_id"]:
            await event.reply("Это личный бот.")
            return

        text = (event.raw_text or "").strip()
        menu = {
            "📥 Запросы": self.scr_requests, "✏️ Скрипты": self.scr_scripts, "💬 Чаты": self.scr_chats,
            "🔑 Слова": self.scr_words, "🏙 Город": self.scr_cities, "⚙️ Настройки": self.scr_settings,
        }
        for label, screen in menu.items():
            if text.startswith(label):
                st["await"] = None
                st.save()
                body, buttons = screen()
                await event.respond(body, buttons=buttons)
                return
        if text in ("/start", "/menu", "Меню"):
            st["await"] = None
            st.save()
            await self.show_menu(self.status_text())
            return

        wait = st["await"]
        if not wait:
            await self.show_menu("Выберите действие кнопками внизу.")
            return
        await self.handle_input(event, wait, text)

    async def handle_input(self, event, wait, text):
        st = self.st
        a = wait["a"]
        st["await"] = None
        c = st.city

        if a in ("script_add", "script_edit"):
            role = wait["role"]
            photo = None
            if event.photo:
                photo = f"{role}_{int(time.time())}.jpg"
                await event.download_media(file=str(MEDIA / photo))
            if not text and not photo:
                st["await"] = wait
                st.save()
                await event.respond("Пришлите текст или фото прайса (можно с подписью).")
                return
            item = {"text": text, "photo": photo}
            if a == "script_add":
                st["scripts"][role].append(item)
            else:
                st["scripts"][role][wait["i"]] = item
            st.save()
            body, buttons = self.scr_role_scripts(role)
            await event.respond("✅ Сохранено.\n\n" + body, buttons=buttons)

        elif a == "chat_add":
            links = [x for x in re.split(r"[\s,]+", text) if x]
            known = {parse_link(x["link"]) for x in c["chats"]}
            added = 0
            for link in links:
                if parse_link(link) in known or not parse_link(link)[1]:
                    continue
                chat = {"link": link}
                c["chats"].append(chat)
                self.enqueue(chat)
                added += 1
            st.save()
            await event.respond(f"Добавлено чатов: {added}. Вступаю по одному с паузой, сообщу о каждом.")

        elif a in ("word_add", "word_del"):
            role = wait["role"]
            words = c.setdefault("stop_words", []) if role == "stop" else c["keywords"].setdefault(role, [])
            for w in split_words(text):
                if a == "word_add" and w not in words:
                    words.append(w)
                elif a == "word_del" and w in words:
                    words.remove(w)
            st.save()
            body, buttons = self.scr_role_words(role)
            await event.respond("✅ Готово.\n\n" + body, buttons=buttons)

        elif a == "template_edit":
            if text:
                st["general_template"] = text
                st.save()
                await event.respond("✅ Шаблон сохранён:\n\n" + text)
            else:
                await event.respond("Шаблон не изменён: пришлите текст.")

        elif a == "city_new":
            name = text.strip()[:40]
            if not name or name in st["cities"]:
                await event.respond("Такой город уже есть или название пустое.")
                return
            st["cities"][name] = {
                "chats": [],
                "keywords": json.loads(json.dumps(c["keywords"])),
                "stop_words": list(c.get("stop_words", [])),
            }
            st["active_city"] = name
            st.save()
            await self.show_menu(f"✅ Город «{name}» создан и включён. Слова скопированы, "
                                 "чаты пустые. Добавьте их в разделе 💬 Чаты.")
        st.save()

    async def ask(self, event, wait, prompt):
        self.st["await"] = wait
        self.st.save()
        await event.respond(prompt, buttons=[[Button.inline("Отмена", b"cancel")]])

    # обработка кнопок -------------------------------------------------------

    async def on_button(self, event):
        st = self.st
        if event.sender_id != st["owner_id"]:
            await event.answer("Это личный бот.")
            return
        data = event.data.decode()
        cmd, _, arg = data.partition(":")

        async def show(screen):
            body, buttons = screen
            try:
                await event.edit(body, buttons=buttons)
            except Exception:
                await event.respond(body, buttons=buttons)

        # --- карточка запроса
        if cmd == "r":
            rid, role = arg.split(":")
            req = st.request(int(rid))
            if not st["scripts"].get(role):
                await event.answer("Для этой роли пока нет скриптов. Добавьте их в ✏️ Скрипты.", alert=True)
                return
            await event.answer("Скопируйте текст ниже и отправьте клиенту")
            ids = await self.send_scripts(role)
            if req:
                req["extra"] = req.get("extra", []) + ids
                st.save()
        elif cmd in ("done", "rej"):
            req = st.request(int(arg))
            if req:
                if cmd == "done":
                    st["contacted"][str(req["author_id"])] = int(time.time())
                await self.close_request(req, "done" if cmd == "done" else "rejected")
            await event.answer(f"{'Отмечено' if cmd == 'done' else 'Убрано'}. Новых запросов: {len(st.pending())}")
        elif data == "req:clear":
            for r in st.pending():
                await self.close_request(r, "rejected")
            await event.answer("Все новые запросы убраны")
            await show(self.scr_requests())
        elif data == "req:again":
            await event.answer()
            for r in st.pending()[-15:]:
                if r.get("card"):
                    try:
                        await self.bot.delete_messages(st["owner_id"], [r["card"]])
                    except Exception:
                        pass
                await self.send_card(r)

        # --- скрипты
        elif cmd == "s":
            await show(self.scr_role_scripts(arg) if arg else self.scr_scripts())
        elif cmd == "sv":
            role, i = arg.split(":")
            i = int(i)
            sc = st["scripts"][role][i]
            await event.answer()
            if sc.get("photo") and (MEDIA / sc["photo"]).exists():
                await self.bot.send_file(st["owner_id"], MEDIA / sc["photo"], caption=sc.get("text") or None)
            else:
                await self.bot.send_message(st["owner_id"], sc.get("text") or "(пусто)", link_preview=False)
            await self.bot.send_message(st["owner_id"], f"Скрипт {i + 1} ({ROLES[role]}). Что сделать?", buttons=[
                [Button.inline("✏️ Изменить", f"se:{role}:{i}".encode()), Button.inline("🗑 Удалить", f"sd:{role}:{i}".encode())],
                [Button.inline("⬆️ Выше", f"su:{role}:{i}".encode()), Button.inline("« Назад", f"s:{role}".encode())],
            ])
        elif cmd == "sa":
            await event.answer()
            await self.ask(event, {"a": "script_add", "role": arg},
                           f"Пришлите текст нового скрипта для роли {ROLES[arg]}.\n"
                           "Можно прислать фото прайса с подписью.")
        elif cmd == "se":
            role, i = arg.split(":")
            await event.answer()
            await self.ask(event, {"a": "script_edit", "role": role, "i": int(i)},
                           "Пришлите новый текст скрипта (или фото с подписью). Старый будет заменён.")
        elif cmd == "sd":
            role, i = arg.split(":")
            st["scripts"][role].pop(int(i))
            st.save()
            await event.answer("Удалено")
            await show(self.scr_role_scripts(role))
        elif cmd == "su":
            role, i = arg.split(":")
            i = int(i)
            lst = st["scripts"][role]
            if i > 0:
                lst[i - 1], lst[i] = lst[i], lst[i - 1]
                st.save()
            await event.answer("Порядок изменён")
            await show(self.scr_role_scripts(role))

        # --- чаты
        elif cmd == "c":
            chat = self.find_chat(arg)
            if not chat:
                await event.answer("Этого чата уже нет в списке")
                await show(self.scr_chats())
                return
            st_label = {"ok": "✅ работает", "error": "❌ не работает", "lost": "❌ не работает"}.get(
                chat.get("status"), "⏳ вступаю или проверяю")
            lines = [f"Чат: {chat.get('title') or chat['link']}", f"Ссылка: {chat['link']}", f"Состояние: {st_label}"]
            if chat.get("error") and chat.get("status") in ("error", "lost"):
                lines.append(f"Причина: {chat['error']}")
            if chat.get("checked"):
                lines.append("Проверен: " + time.strftime("%d.%m %H:%M", time.localtime(chat["checked"])) + " (время сервера)")
            buttons = [[Button.inline("🔄 Проверить", f"cc:{arg}".encode())]]
            if chat.get("status") in ("error", "lost"):
                buttons[0].append(Button.inline("↪️ Вступить заново", f"cj:{arg}".encode()))
            buttons.append([Button.inline("🗑 Убрать из списка", f"cd:{arg}".encode()), Button.inline("« Назад", b"c-back")])
            await show(("\n".join(lines), buttons))
        elif cmd == "cc":
            chat = self.find_chat(arg)
            if chat:
                await event.answer("Проверяю...")
                ok = await self.check_chat(chat) if chat.get("peer_id") else False
                await self.bot.send_message(st["owner_id"], f"{'✅ Работает' if ok else '❌ Не работает'}: "
                                            f"{chat.get('title') or chat['link']}" +
                                            ("" if ok else f"\nПричина: {chat.get('error') or 'чат ещё не подключён'}"))
            else:
                await event.answer("Этого чата уже нет в списке")
        elif cmd == "cj":
            chat = self.find_chat(arg)
            if chat:
                chat["status"] = "queued"
                chat.pop("error", None)
                self.enqueue(chat)
                st.save()
                await event.answer("Пробую вступить заново, сообщу результат")
            else:
                await event.answer("Этого чата уже нет в списке")
        elif data == "call":
            await event.answer("Проверяю все чаты, это займёт пару минут")
            async def go():
                ok, bad = await self.check_all_chats()
                await self.bot.send_message(st["owner_id"], f"🔄 Проверка закончена: ✅ работает {ok}, ❌ не работает {bad}.",
                                            buttons=[[Button.inline("💬 Открыть список чатов", b"c-back")]])
            asyncio.create_task(go())
        elif cmd == "cd":
            chats = st.city["chats"]
            chat = self.find_chat(arg)
            if chat:
                chats.remove(chat)
                self.removed_chat = chat
                st.save()
            await event.answer("Чат убран")
            body, buttons = self.scr_chats()
            if chat:
                body = f"🗑 Убран: {chat.get('title') or chat['link']}\n\n" + body
                buttons.insert(0, [Button.inline("↩️ Вернуть", b"cundo")])
            await show((body, buttons))
        elif data == "cundo":
            chat = getattr(self, "removed_chat", None)
            if chat and chat not in st.city["chats"]:
                st.city["chats"].append(chat)
                self.removed_chat = None
                st.save()
                await event.answer("Чат возвращён")
            await show(self.scr_chats())
        elif data == "c-back":
            await show(self.scr_chats())
        elif data == "ca":
            await event.answer()
            await self.ask(event, {"a": "chat_add"},
                           "Пришлите ссылку на чат, например t.me/danang_woman или @danang_woman.\n"
                           "Можно сразу несколько, каждую с новой строки.")

        # --- слова
        elif cmd == "w":
            await show(self.scr_role_words(arg) if arg else self.scr_words())
        elif cmd in ("wa", "wd"):
            await event.answer()
            what = "добавить" if cmd == "wa" else "убрать"
            await self.ask(event, {"a": "word_add" if cmd == "wa" else "word_del", "role": arg},
                           f"Напишите слова, которые нужно {what}, через запятую.\nНапример: окрасить, покраска, airtouch")

        # --- города
        elif cmd == "city":
            if arg in st["cities"]:
                st["active_city"] = arg
                st.save()
                self.queue_unjoined()
                await event.answer(f"Включён город {arg}")
            await show(self.scr_cities())
        elif data == "citynew":
            await event.answer()
            await self.ask(event, {"a": "city_new"}, "Напишите название нового города, например: Хошимин")

        # --- настройки
        elif data == "set:auto":
            if st["auto_reply"]:
                st["auto_reply"] = False
                st.save()
                await event.answer("Автоответ выключен")
                await show(self.scr_settings())
            else:
                await show((
                    "⚠️ Включить автоответ?\n\n"
                    "Запасной аккаунт будет сам писать найденным людям в личку и присылать скрипты роли. "
                    "Telegram часто блокирует аккаунты, которые пишут незнакомым людям. "
                    "Если это случится, запасной аккаунт перестанет читать чаты и поиск остановится.\n\n"
                    f"Ограничения: не больше {AUTO_MAX_PER_HOUR} в час и {AUTO_MAX_PER_DAY} в день, "
                    "каждому человеку один раз, тем, кому вы уже писали, не пишет.",
                    [[Button.inline("⚠️ Да, включить", b"set:auto-yes"), Button.inline("« Нет", b"set:back")]]))
        elif data == "set:auto-yes":
            st["auto_reply"] = True
            st.save()
            await event.answer("Автоответ включён")
            await show(self.scr_settings())
        elif data == "set:back":
            await show(self.scr_settings())
        elif data == "set:copies":
            st["spare_copies"] = not st.get("spare_copies", True)
            st.save()
            await event.answer("Копии включены" if st["spare_copies"] else "Копии выключены")
            await show(self.scr_settings())
        elif data == "set:tpl":
            await event.answer()
            await self.ask(event, {"a": "template_edit"},
                           "Пришлите новый общий шаблон для запасного аккаунта.\n"
                           f"Сейчас:\n{self.general_template()}")
        elif data == "req:scan":
            await event.answer("Начинаю проверку, это займёт несколько минут")
            async def go():
                result = await self.scan_history()
                await self.bot.send_message(st["owner_id"], result)
            asyncio.create_task(go())
        elif data == "set:pause":
            st["paused"] = not st["paused"]
            st.save()
            await event.answer("Поиск на паузе" if st["paused"] else "Поиск продолжается")
            await show(self.scr_settings())

        elif data == "cancel":
            st["await"] = None
            st.save()
            await event.answer("Отменено")
            try:
                await event.delete()
            except Exception:
                pass
        else:
            await event.answer()


# ================================================================ запуск

def ensure_qrcode():
    try:
        import qrcode
    except ImportError:
        import subprocess
        print("Устанавливаю модуль для QR-кода...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "qrcode"])
        import qrcode
    return qrcode


def print_qr(url):
    qrcode = ensure_qrcode()
    qr = qrcode.QRCode(border=2)
    qr.add_data(url)
    qr.make(fit=True)
    print()
    qr.print_ascii(invert=True)
    print()


async def finish_password(client):
    from getpass import getpass
    while True:
        pw = getpass("На запасном аккаунте стоит облачный пароль. Введите его (символы не видны): ")
        try:
            await client.sign_in(password=pw)
            return
        except Exception as e:
            print(f"Не подошло: {e}. Попробуйте ещё раз.")


async def login_qr(client):
    from telethon.errors import SessionPasswordNeededError
    print("\nВход по QR-коду.")
    print("На телефоне, где открыт ЗАПАСНОЙ аккаунт: Настройки → Устройства → «Подключить устройство»")
    print("(Settings → Devices → Link Desktop Device) и наведите камеру на код ниже.")
    print("Если код не помещается, уменьшите масштаб страницы (Ctrl или Cmd и минус).")
    qr = await client.qr_login()
    for _ in range(15):
        print_qr(qr.url)
        print("Жду сканирования... (код обновляется каждые ~30 секунд)")
        try:
            await qr.wait()
            return True
        except asyncio.TimeoutError:
            print("\nКод устарел, показываю новый.")
            await qr.recreate()
        except SessionPasswordNeededError:
            await finish_password(client)
            return True
    return False


async def login_code(client):
    from telethon.errors import SessionPasswordNeededError
    phone = input("Номер телефона запасного аккаунта (с +): ").strip()
    await client.send_code_request(phone)
    code = input("Код из Telegram: ").strip()
    try:
        await client.sign_in(phone, code)
    except SessionPasswordNeededError:
        await finish_password(client)


async def setup():
    """Первая настройка: ключи + вход в запасной аккаунт."""
    print("\n=== Настройка помощника ===\n")
    load_env()
    if all(os.environ.get(k) for k in ("TG_API_ID", "TG_API_HASH", "BOT_TOKEN", "OWNER")):
        print("Ключи уже сохранены, пропускаю этот шаг.")
        api_id, api_hash = os.environ["TG_API_ID"], os.environ["TG_API_HASH"]
    else:
        print("Ключи от запасного аккаунта берутся на https://my.telegram.org (API development tools).")
        api_id = input("api_id: ").strip()
        api_hash = input("api_hash: ").strip()
        print("\nКод бота выдаёт @BotFather после команды /newbot.")
        token = input("Код (token) бота: ").strip()
        owner = input("\nВаш ОСНОВНОЙ аккаунт (@username): ").strip()
        ENV_FILE.write_text(
            f"TG_API_ID={api_id}\nTG_API_HASH={api_hash}\nBOT_TOKEN={token}\nOWNER={owner}\n", encoding="utf-8")
        os.chmod(ENV_FILE, 0o600)
    DATA.mkdir(exist_ok=True)

    client = TelegramClient(str(DATA / "spare"), int(api_id), api_hash)
    await client.connect()
    if await client.is_user_authorized():
        me = await client.get_me()
        print(f"\n✅ Запасной аккаунт уже подключён: {get_display_name(me)}")
        await client.disconnect()
        return

    print("\nКак войти в ЗАПАСНОЙ аккаунт?")
    print("  1 — по QR-коду (рекомендую)")
    print("  2 — по коду из Telegram")
    choice = input("Введите 1 или 2 и нажмите Enter [1]: ").strip() or "1"
    if choice == "2":
        await login_code(client)
    else:
        if not await login_qr(client):
            print("\nНе дождался сканирования. Запустите настройку ещё раз.")
            await client.disconnect()
            return

    me = await client.get_me()
    print(f"\n✅ Вход выполнен: {get_display_name(me)}")
    await client.disconnect()
    print("Готово. Теперь запустите помощника: systemctl restart vadim-helper\n")


async def run():
    load_env()
    api_id = int(os.environ["TG_API_ID"])
    api_hash = os.environ["TG_API_HASH"]
    store = Store()

    user = TelegramClient(str(DATA / "spare"), api_id, api_hash)
    await user.connect()
    if not await user.is_user_authorized():
        sys.exit("Запасной аккаунт не подключён. Запустите: venv/bin/python app.py setup")
    bot = TelegramClient(str(DATA / "bot"), api_id, api_hash)
    await bot.start(bot_token=os.environ["BOT_TOKEN"])

    h = Helper(user, bot, store, os.environ["OWNER"])
    h.me_id = (await user.get_me()).id
    h.bot_username = (await bot.get_me()).username
    user.add_event_handler(h.on_chat_message, events.NewMessage(incoming=True))
    user.add_event_handler(h.on_chat_message, events.MessageEdited(incoming=True))
    bot.add_event_handler(h.on_bot_message, events.NewMessage(incoming=True))
    bot.add_event_handler(h.on_button, events.CallbackQuery())

    asyncio.create_task(h.join_worker())
    asyncio.create_task(h.poll_worker())
    asyncio.create_task(h.health_worker())
    if store["owner_id"]:
        h.queue_unjoined()
        await h.show_menu("🔄 Помощник перезапущен.\n\n" + h.status_text())
    log.info("Помощник работает")
    await asyncio.gather(user.run_until_disconnected(), bot.run_until_disconnected())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        asyncio.run(setup())
    else:
        asyncio.run(run())
