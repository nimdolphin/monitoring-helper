"""
Второй помощник Вадима: ищет клиентов в Threads, Instagram и Reddit.

Это отдельный Telegram-бот со своим чатом. Он не трогает «Мониторинг»,
только читает оттуда скрипты (data/state.json), чтобы их можно было
прислать кнопкой под заявкой.

Запуск:
  venv/bin/python social.py setup   — один раз: код нового бота
  venv/bin/python social.py         — обычная работа (служба vadim-social)
"""

import asyncio
import html
import json
import logging
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from base64 import b64encode
from datetime import datetime, timezone
from pathlib import Path

from telethon import Button, TelegramClient, events

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:  # нет базы часовых поясов
    TZ = None

BASE = Path(__file__).resolve().parent
DATA = BASE / "data_social"
STATE_FILE = DATA / "state.json"
SECRETS_FILE = DATA / "secrets.json"
DEFAULTS_FILE = BASE / "social_defaults.json"
ENV_FILE = BASE / ".env"                 # общий с «Мониторингом»: TG_API_ID, TG_API_HASH, OWNER
SOCIAL_ENV = BASE / ".env.social"        # код нового бота
HELPER_STATE = BASE / "data" / "state.json"   # скрипты «Мониторинга»
HELPER_MEDIA = BASE / "data" / "media"

ROLES = {"barber": "💈 Барбер", "colorist": "🎨 Колорист", "hairdresser": "✂️ Парикмахер"}
ROLE_SHORT = {"barber": "Барбер", "colorist": "Колорист", "hairdresser": "Парикмахер"}
SOURCES = {"threads": "Threads", "instagram": "Instagram", "reddit": "Reddit"}

GRAPH = "https://graph.facebook.com/v25.0"
THREADS = "https://graph.threads.com"
THREADS_SEARCH_LIMIT = 2000     # Meta разрешает 2200 запросов в сутки, держим запас
PROFILE_LIMIT = 900             # просмотр профилей: Meta разрешает 1000 в сутки
IG_TAG_LIMIT = 30               # Instagram: 30 разных хэштегов за 7 дней
MAX_CARDS_PER_CHECK = 15
KEEP_REQUESTS = 500
KEEP_SEEN = 5000
PROFILE_CACHE_DAYS = 7
INTERVALS = [10, 15, 20, 30, 60, 120]
CITY_LISTS = ("terms", "hashtags", "subs", "city_words", "other_city_words")

log = logging.getLogger("social")


class ApiError(Exception):
    def __init__(self, msg, status=0, code=None):
        super().__init__(msg)
        self.status = status
        self.code = code

    @property
    def auth_problem(self):
        return self.status in (401, 403) or self.code in (190, 102, 463, 467)


# ================================================================ данные

def load_env(path):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def write_json(path, data, private=False):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if private:
        os.chmod(tmp, 0o600)
    tmp.replace(path)


class Store:
    def __init__(self):
        DATA.mkdir(exist_ok=True)
        defaults = json.loads(DEFAULTS_FILE.read_text(encoding="utf-8"))
        self.s = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else defaults
        for k, v in defaults.items():
            self.s.setdefault(k, v)
            if isinstance(v, dict) and k in SOURCES:
                for kk, vv in v.items():
                    self.s[k].setdefault(kk, vv)
        for k, v in {"owner_id": None, "paused": False, "requests": [], "next_id": 1, "await": None,
                     "contacted": {}, "seen": {}, "profiles": {}, "ig_tags": {}, "usage": {},
                     "errors": {}, "hide_unknown": True, "translate": True}.items():
            self.s.setdefault(k, v)
        for src in SOURCES:
            self.s["seen"].setdefault(src, [])
        self.secrets = json.loads(SECRETS_FILE.read_text(encoding="utf-8")) if SECRETS_FILE.exists() else {}
        self.save()

    def save(self):
        write_json(STATE_FILE, self.s)

    def save_secrets(self):
        write_json(SECRETS_FILE, self.secrets, private=True)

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

    def is_seen(self, src, key):
        return key in self.s["seen"][src]

    def mark_seen(self, src, key):
        lst = self.s["seen"][src]
        lst.append(key)
        if len(lst) > KEEP_SEEN:
            del lst[:len(lst) - KEEP_SEEN]

    def count_use(self, what, n=1):
        """Счётчик запросов к соцсетям за последние сутки."""
        now = time.time()
        lst = [t for t in self.s["usage"].get(what, []) if now - t < 86400]
        lst += [now] * n
        self.s["usage"][what] = lst
        return len(lst)

    def used(self, what):
        now = time.time()
        return sum(1 for t in self.s["usage"].get(what, []) if now - t < 86400)


# ================================================================ текст

def normalize(text):
    text = unicodedata.normalize("NFC", (text or "").lower()).replace("ё", "е")
    return re.sub(r"\s+", " ", text)


def hits(text, words):
    """Слово ищется с начала слова: «стен» найдёт «стены», но не «естественный»."""
    t = normalize(text)
    out = []
    for w in words:
        n = normalize(w)
        if n and re.search(r"(?<!\w)" + re.escape(n), t):
            out.append(w)
    return out


def is_latin(text):
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return False
    return sum(1 for ch in letters if "a" <= ch.lower() <= "z") / len(letters) > 0.6


def _translate(text):
    """Перевод на русский. Бесплатные сервисы без ключа: Google, запасной MyMemory."""
    text = text[:1500]
    try:
        r = _http_raw("https://translate.googleapis.com/translate_a/single",
                      {"client": "gtx", "sl": "auto", "tl": "ru", "dt": "t", "q": text})
        data = json.loads(r)
        out = "".join(part[0] for part in data[0] if part and part[0])
        if out.strip():
            return out.strip()
    except Exception as e:
        log.info("Google-перевод не сработал: %s", e)
    try:
        r = json.loads(_http_raw("https://api.mymemory.translated.net/get",
                                 {"q": text[:480], "langpair": "en|ru"}))
        out = (r.get("responseData") or {}).get("translatedText") or ""
        if out.strip() and r.get("responseStatus") == 200:
            return out.strip()
    except Exception as e:
        log.info("MyMemory-перевод не сработал: %s", e)
    return None


def _http_raw(url, params):
    url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8")


def find_roles(text, keywords):
    found = {}
    for role, words in keywords.items():
        h = hits(text, words)
        if h:
            found[role] = h
    return found


def split_words(text):
    return [w.strip().lower() for w in re.split(r"[,\n;]+", text or "") if w.strip()]


def city_verdict(text, st):
    """'here' — наш город, 'other' — другой город, None — не ясно."""
    here = hits(text, st.city["city_words"])
    other = hits(text, st.city["other_city_words"])
    if here and len(here) >= len(other):
        return "here"
    if other:
        return "other"
    return None


def when(ts):
    dt = datetime.fromtimestamp(ts, TZ) if TZ else datetime.fromtimestamp(ts)
    now = datetime.now(TZ) if TZ else datetime.now()
    if dt.date() == now.date():
        return f"сегодня {dt:%H:%M}"
    if (now.date() - dt.date()).days == 1:
        return f"вчера {dt:%H:%M}"
    return f"{dt:%d.%m %H:%M}"


def parse_ts(value):
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z").timestamp())
    except Exception:
        return int(time.time())


def extract_code(text):
    """Код входа: из ссылки целиком или сам код. Убирает хвост #_ / #_=_."""
    text = text.strip()
    m = re.search(r"[?&]code=([^&#\s]+)", text)
    code = urllib.parse.unquote(m.group(1)) if m else text.split()[0] if text else ""
    return code.split("#")[0].strip()


# ================================================================ интернет

def _http(method, url, params=None, data=None, headers=None):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            err = json.loads(raw)
        except Exception:
            err = {}
        inner = err.get("error") if isinstance(err.get("error"), dict) else {}
        msg = inner.get("error_user_msg") or inner.get("message") or err.get("message") or str(err.get("error") or raw[:200])
        raise ApiError(f"{e.code}: {msg}", e.code, inner.get("code"))
    except urllib.error.URLError as e:
        raise ApiError(f"нет связи: {e.reason}")


async def http(method, url, **kw):
    return await asyncio.to_thread(_http, method, url, **kw)


# ================================================================ соцсети

class Threads:
    def __init__(self, store):
        self.st = store

    @property
    def sec(self):
        return self.st.secrets

    def ready(self):
        return bool(self.sec.get("threads_token"))

    def auth_link(self):
        q = urllib.parse.urlencode({
            "client_id": self.sec["threads_app_id"], "redirect_uri": self.st["redirect_uri"],
            "scope": "threads_basic,threads_keyword_search,threads_profile_discovery",
            "response_type": "code", "state": "threads"})
        return f"https://threads.com/oauth/authorize?{q}"

    async def connect(self, code):
        s = self.sec
        short = await http("POST", f"{THREADS}/oauth/access_token", data={
            "client_id": s["threads_app_id"], "client_secret": s["threads_app_secret"],
            "grant_type": "authorization_code", "redirect_uri": self.st["redirect_uri"], "code": code})
        long = await http("GET", f"{THREADS}/access_token", params={
            "grant_type": "th_exchange_token", "client_secret": s["threads_app_secret"],
            "access_token": short["access_token"]})
        s["threads_token"] = long["access_token"]
        s["threads_token_ts"] = int(time.time())
        s["threads_expires"] = int(time.time()) + int(long.get("expires_in", 60 * 86400))
        me = await http("GET", f"{THREADS}/v1.0/me", params={"fields": "id,username", "access_token": s["threads_token"]})
        s["threads_username"] = me.get("username")
        self.st.save_secrets()
        return me.get("username")

    async def refresh(self):
        s = self.sec
        if not self.ready() or time.time() - s.get("threads_token_ts", 0) < 7 * 86400:
            return
        r = await http("GET", f"{THREADS}/refresh_access_token", params={
            "grant_type": "th_refresh_token", "access_token": s["threads_token"]})
        s["threads_token"] = r["access_token"]
        s["threads_token_ts"] = int(time.time())
        s["threads_expires"] = int(time.time()) + int(r.get("expires_in", 60 * 86400))
        self.st.save_secrets()

    async def search(self, term, since):
        if self.st.used("threads_search") >= THREADS_SEARCH_LIMIT:
            raise ApiError("достигнут суточный лимит поиска Meta, продолжу позже")
        r = await http("GET", f"{THREADS}/v1.0/keyword_search", params={
            "q": term, "search_type": "RECENT", "since": int(since), "limit": 50,
            "fields": "id,text,permalink,timestamp,username,is_reply",
            "access_token": self.sec["threads_token"]})
        data = r.get("data", [])
        if data:  # пустые ответы Meta не считает
            self.st.count_use("threads_search")
        return data

    async def profile_city(self, username):
        """Ищет город в «о себе» и последних постах автора. Возвращает (verdict, откуда)."""
        st = self.st
        cache = st["profiles"].get(username)
        if cache and time.time() - cache["ts"] < PROFILE_CACHE_DAYS * 86400:
            return cache["city"], cache.get("where")
        if st.used("threads_profile") >= PROFILE_LIMIT:
            return None, None
        verdict, where = None, None
        token = self.sec["threads_token"]
        try:
            st.count_use("threads_profile")
            p = await http("GET", f"{THREADS}/v1.0/profile_lookup", params={
                "username": username, "fields": "username,name,biography", "access_token": token})
            verdict = city_verdict(f"{p.get('name', '')} {p.get('biography', '')}", st)
            where = "из профиля" if verdict else None
            if verdict is None:
                st.count_use("threads_profile")
                posts = await http("GET", f"{THREADS}/v1.0/profile_posts", params={
                    "username": username, "fields": "text", "limit": 25, "access_token": token})
                texts = " \n ".join(x.get("text", "") for x in posts.get("data", []))
                verdict = city_verdict(texts, st)
                where = "из его постов" if verdict else None
        except ApiError as e:
            if e.auth_problem and e.status == 401:
                raise
            log.info("Профиль %s не открылся: %s", username, e)
        st["profiles"][username] = {"ts": int(time.time()), "city": verdict, "where": where}
        return verdict, where


class Instagram:
    def __init__(self, store):
        self.st = store

    @property
    def sec(self):
        return self.st.secrets

    def ready(self):
        return bool(self.sec.get("fb_token") and self.sec.get("ig_user_id"))

    def auth_link(self):
        q = urllib.parse.urlencode({
            "client_id": self.sec["fb_app_id"], "redirect_uri": self.st["redirect_uri"],
            "scope": "instagram_basic,pages_show_list,pages_read_engagement,business_management",
            "response_type": "code", "state": "instagram"})
        return f"https://www.facebook.com/v25.0/dialog/oauth?{q}"

    async def connect(self, code):
        s = self.sec
        short = await http("GET", f"{GRAPH}/oauth/access_token", params={
            "client_id": s["fb_app_id"], "client_secret": s["fb_app_secret"],
            "redirect_uri": self.st["redirect_uri"], "code": code})
        await self._exchange(short["access_token"])
        pages = await http("GET", f"{GRAPH}/me/accounts", params={
            "fields": "name,instagram_business_account{id,username}", "access_token": s["fb_token"]})
        for page in pages.get("data", []):
            ig = page.get("instagram_business_account")
            if ig:
                s["ig_user_id"] = ig["id"]
                s["ig_username"] = ig.get("username")
                self.st.save_secrets()
                return ig.get("username") or ig["id"]
        self.st.save_secrets()
        raise ApiError("Не нашёл Instagram, привязанный к вашей странице Facebook. "
                       "Проверьте, что Instagram профессиональный и привязан к странице.")

    async def _exchange(self, token):
        s = self.sec
        r = await http("GET", f"{GRAPH}/oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": s["fb_app_id"],
            "client_secret": s["fb_app_secret"], "fb_exchange_token": token})
        s["fb_token"] = r["access_token"]
        s["fb_expires"] = int(time.time()) + int(r.get("expires_in", 60 * 86400))
        self.st.save_secrets()

    async def refresh(self):
        if self.ready() and self.sec.get("fb_expires", 0) - time.time() < 20 * 86400:
            await self._exchange(self.sec["fb_token"])

    def tags_this_week(self):
        now = time.time()
        return [t for t, info in self.st["ig_tags"].items() if now - info.get("first", 0) < 7 * 86400]

    async def tag_id(self, tag):
        st = self.st
        info = st["ig_tags"].get(tag)
        now = time.time()
        if info and info.get("id"):
            if now - info.get("first", 0) >= 7 * 86400:
                if len(self.tags_this_week()) >= IG_TAG_LIMIT:
                    return None
                info["first"] = now   # снова считается одним из 30
            return info["id"]
        if len(self.tags_this_week()) >= IG_TAG_LIMIT:
            return None
        r = await http("GET", f"{GRAPH}/ig_hashtag_search", params={
            "user_id": self.sec["ig_user_id"], "q": tag, "access_token": self.sec["fb_token"]})
        data = r.get("data", [])
        if not data:
            return None
        st["ig_tags"][tag] = {"id": data[0]["id"], "first": now}
        return data[0]["id"]

    async def recent(self, tag):
        hid = await self.tag_id(tag)
        if not hid:
            return None
        r = await http("GET", f"{GRAPH}/{hid}/recent_media", params={
            "user_id": self.sec["ig_user_id"], "limit": 50,
            "fields": "id,caption,permalink,timestamp,media_type", "access_token": self.sec["fb_token"]})
        return r.get("data", [])


class Reddit:
    def __init__(self, store):
        self.st = store
        self.token = None
        self.token_until = 0

    @property
    def sec(self):
        return self.st.secrets

    def ready(self):
        return bool(self.sec.get("reddit_id") and self.sec.get("reddit_secret"))

    @property
    def ua(self):
        return f"linux:vadim-social-monitor:v1.0 (by /u/{self.sec.get('reddit_user') or 'unknown'})"

    async def auth(self, force=False):
        if self.token and time.time() < self.token_until and not force:
            return self.token
        basic = b64encode(f"{self.sec['reddit_id']}:{self.sec['reddit_secret']}".encode()).decode()
        r = await http("POST", "https://www.reddit.com/api/v1/access_token",
                       data={"grant_type": "client_credentials"},
                       headers={"Authorization": f"Basic {basic}", "User-Agent": self.ua})
        if "access_token" not in r:
            raise ApiError(f"Reddit не выдал доступ: {r.get('error', r)}", 401)
        self.token = r["access_token"]
        self.token_until = time.time() + int(r.get("expires_in", 3600)) - 120
        return self.token

    async def get(self, path, **params):
        token = await self.auth()
        return await http("GET", f"https://oauth.reddit.com{path}", params={**params, "raw_json": 1},
                          headers={"Authorization": f"Bearer {token}", "User-Agent": self.ua})

    async def listing(self, sub):
        items = []
        for kind in ("new", "comments"):
            r = await self.get(f"/r/{sub}/{kind}", limit=100)
            for ch in r.get("data", {}).get("children", []):
                d = ch.get("data", {})
                if ch.get("kind") == "t3":
                    text = f"{d.get('title', '')}\n{d.get('selftext', '')}"
                else:
                    text = d.get("body", "")
                items.append({"id": d.get("name"), "text": text, "author": d.get("author"),
                              "link": "https://www.reddit.com" + d.get("permalink", ""),
                              "ts": int(d.get("created_utc", time.time())), "sub": sub,
                              "comment": ch.get("kind") == "t1"})
        return items

    async def author_city(self, author):
        st = self.st
        key = f"reddit:{author}"
        cache = st["profiles"].get(key)
        if cache and time.time() - cache["ts"] < PROFILE_CACHE_DAYS * 86400:
            return cache["city"], cache.get("where")
        verdict = None
        try:
            r = await self.get(f"/user/{author}/overview", limit=50)
            parts = []
            for ch in r.get("data", {}).get("children", []):
                d = ch.get("data", {})
                parts += [d.get("subreddit", ""), d.get("title", ""), d.get("selftext", ""), d.get("body", "")]
            verdict = city_verdict(" \n ".join(parts), st)
        except ApiError as e:
            log.info("История %s не открылась: %s", author, e)
        where = "из его истории" if verdict else None
        st["profiles"][key] = {"ts": int(time.time()), "city": verdict, "where": where}
        return verdict, where


# ================================================================ бот

class Social:
    def __init__(self, bot, store, owner_username):
        self.bot = bot
        self.st = store
        self.owner_username = owner_username.lstrip("@").lower()
        self.threads = Threads(store)
        self.instagram = Instagram(store)
        self.reddit = Reddit(store)
        self.locks = {s: asyncio.Lock() for s in SOURCES}
        self.wake = {s: asyncio.Event() for s in SOURCES}

    def api(self, src):
        return getattr(self, src)

    # ---------------------------------------------------------- проверка соцсетей

    async def source_worker(self, src):
        await asyncio.sleep(10)
        while True:
            cfg = self.st[src]
            if cfg["on"] and not self.st["paused"] and self.st["owner_id"] and self.api(src).ready():
                await self.check(src)
            try:
                await asyncio.wait_for(self.wake[src].wait(), timeout=cfg["interval"] * 60)
            except asyncio.TimeoutError:
                pass
            self.wake[src].clear()

    async def check(self, src, manual=False):
        """Одна проверка соцсети. Возвращает число новых заявок или None при ошибке."""
        async with self.locks[src]:
            before = self.st["next_id"]
            try:
                await getattr(self, f"check_{src}")()
                self.st[src]["last_check"] = int(time.time())
                if self.st["errors"].pop(src, None):
                    await self.say(f"✅ {SOURCES[src]} снова работает.")
            except ApiError as e:
                await self.report_error(src, e)
                return None
            except Exception as e:
                log.exception("Проверка %s", src)
                await self.report_error(src, ApiError(str(e)[:200]))
                return None
            finally:
                self.st.save()
            return self.st["next_id"] - before

    async def report_error(self, src, e):
        old = self.st["errors"].get(src)
        text = str(e)
        self.st["errors"][src] = {"text": text, "ts": int(time.time())}
        if old and old["text"] == text and time.time() - old["ts"] < 6 * 3600:
            self.st["errors"][src]["ts"] = old["ts"]
            return
        hint = " Похоже, нужно подключить заново: откройте раздел ниже." if e.auth_problem else ""
        await self.say(f"⚠️ <b>{SOURCES[src]}</b>: {html.escape(text)}.{hint}",
                       buttons=[[Button.inline(f"Открыть {SOURCES[src]}", f"src:{src}".encode())]])

    def passes(self, src, text):
        """Общие фильтры: исключения, вопросы, роли. Возвращает (роли, слова) или None."""
        st = self.st
        if not text or hits(text, st["stop_words"]):
            return None
        found = find_roles(text, st["keywords"])
        if not found:
            return None
        q = hits(text, st["question_words"])
        if st[src]["only_questions"] and not q:
            return None
        roles = sorted(found, key=lambda r: -len(found[r]))
        return roles, sum(found.values(), []) + q

    async def check_threads(self):
        cfg = self.st["threads"]
        api = self.threads
        since = max(cfg.get("last_check") or 0, time.time() - 86400) - 600
        sent = 0
        for term in list(self.st.city["terms"]):
            for post in await api.search(term, since):
                key = post.get("id")
                if not key or self.st.is_seen("threads", key):
                    continue
                self.st.mark_seen("threads", key)
                text = post.get("text") or ""
                user = post.get("username") or ""
                ok = self.passes("threads", text)
                if not ok:
                    continue
                verdict, where = city_verdict(text, self.st), "из поста"
                if verdict is None:
                    where = None
                    if cfg.get("use_profile", True) and user:
                        verdict, where = await api.profile_city(user)
                if not self.city_ok(verdict):
                    continue
                if sent < MAX_CARDS_PER_CHECK:
                    await self.new_request("threads", ok, text, author=user,
                                           link=post.get("permalink"), ts=parse_ts(post.get("timestamp")),
                                           profile=f"https://www.threads.com/@{user}" if user else None,
                                           city=verdict, where=where, place=f"поиск: {term}",
                                           reply=bool(post.get("is_reply")))
                    sent += 1
            await asyncio.sleep(1)

    async def check_instagram(self):
        cfg = self.st["instagram"]
        sent = 0
        skipped = []
        for tag in list(self.st.city["hashtags"]):
            media = await self.instagram.recent(tag)
            if media is None:
                skipped.append(tag)
                continue
            for m in media:
                key = m.get("id")
                if not key or self.st.is_seen("instagram", key):
                    continue
                self.st.mark_seen("instagram", key)
                text = m.get("caption") or ""
                ok = self.passes("instagram", text)
                if not ok:
                    continue
                verdict, where = city_verdict(text, self.st), "из подписи"
                if verdict is None and city_verdict(tag, self.st) == "here":
                    verdict, where = "here", f"по хэштегу #{tag}"
                if verdict is None:
                    where = None
                if not self.city_ok(verdict):
                    continue
                if sent < MAX_CARDS_PER_CHECK:
                    await self.new_request("instagram", ok, text, author=None, link=m.get("permalink"),
                                           ts=parse_ts(m.get("timestamp")), profile=None,
                                           city=verdict, where=where, place=f"#{tag}")
                    sent += 1
            await asyncio.sleep(1)
        if skipped and not cfg.get("warned_limit"):
            cfg["warned_limit"] = True
            await self.say("⚠️ Instagram: лимит 30 хэштегов в неделю исчерпан, пропускаю: "
                           + ", ".join("#" + t for t in skipped))
        elif not skipped:
            cfg["warned_limit"] = False

    async def check_reddit(self):
        cfg = self.st["reddit"]
        sent = 0
        for sub in list(self.st.city["subs"]):
            sub_is_city = city_verdict(sub, self.st) == "here"
            for item in await self.reddit.listing(sub):
                key = item["id"]
                if not key or self.st.is_seen("reddit", key):
                    continue
                self.st.mark_seen("reddit", key)
                if item["author"] in (None, "[deleted]", "AutoModerator"):
                    continue
                if time.time() - item["ts"] > 3 * 86400:
                    continue
                ok = self.passes("reddit", item["text"])
                if not ok:
                    continue
                verdict, where = city_verdict(item["text"], self.st), "из поста"
                if verdict is None and sub_is_city:
                    verdict, where = "here", f"r/{sub}"
                if verdict is None:
                    where = None
                    if cfg.get("use_profile", True):
                        verdict, where = await self.reddit.author_city(item["author"])
                if not self.city_ok(verdict):
                    continue
                if sent < MAX_CARDS_PER_CHECK:
                    await self.new_request("reddit", ok, item["text"], author=item["author"], link=item["link"],
                                           ts=item["ts"], profile=f"https://www.reddit.com/user/{item['author']}",
                                           city=verdict, where=where,
                                           place=f"r/{sub}" + (" · комментарий" if item["comment"] else ""))
                    sent += 1
            await asyncio.sleep(1)

    def city_ok(self, verdict):
        if verdict == "other":
            return False
        if verdict is None and self.st["hide_unknown"]:
            return False
        return True

    # ---------------------------------------------------------- заявки

    async def new_request(self, src, ok, text, author, link, ts, profile, city, where, place, reply=False):
        st = self.st
        roles, words = ok
        if link and any(r.get("link") == link for r in st["requests"]):
            return
        req = {
            "id": st["next_id"], "status": "new", "src": src, "ts": int(time.time()), "post_ts": ts,
            "roles": roles, "words": words, "author": author, "link": link, "profile": profile,
            "city": city, "city_name": st["active_city"], "where": where, "place": place, "reply": reply, "text": text[:1500], "card": None,
            "extra": [],
        }
        if st["translate"] and is_latin(text):
            req["latin"] = True
            req["translation"] = await asyncio.to_thread(_translate, text)
        st["next_id"] += 1
        st["requests"].append(req)
        st["requests"] = st["requests"][-KEEP_REQUESTS:]
        st.save()
        await self.send_card(req)

    def card(self, req):
        e = html.escape
        roles = " / ".join(ROLES[r] for r in req["roles"])
        if req["city"] == "here":
            city = f"📍 {e(req.get('city_name') or self.st['active_city'])} ({e(req['where'] or '')})"
        else:
            city = "❔ Город не ясен"
        lines = [
            f"<b>{SOURCES[req['src']].upper()}</b>  ·  №{req['id']}",
            f"<b>{roles}</b>",
            city,
            "",
        ]
        if req["author"]:
            lines.append(f"<b>@{e(req['author'])}</b>" if req["src"] == "threads" else f"<b>u/{e(req['author'])}</b>")
            seen = self.st["contacted"].get(f"{req['src']}:{req['author'].lower()}")
            if seen:
                lines.append("<i>Вы уже отвечали этому человеку.</i>")
        elif req["src"] == "instagram":
            lines.append("<i>Instagram не показывает автора: откройте пост.</i>")
        lines.append(f"«{e(req['text'][:900])}»")
        if req.get("translation"):
            lines += ["", f"<b>Перевод:</b> «{e(req['translation'][:900])}»"]
        lines += [
            "",
            f"<i>{e(when(req['post_ts']))} · {e(req['place'])}" + (" · ответ в ветке" if req.get("reply") else "") + "</i>",
            f"<i>слова: {e(', '.join(dict.fromkeys(req['words'])))}</i>",
            "",
            f"Новых заявок: {len(self.st.pending())}",
        ]
        rid = req["id"]
        buttons = []
        row = []
        if req["link"]:
            row.append(Button.url("Открыть пост", req["link"]))
        if req["profile"]:
            row.append(Button.url("Профиль", req["profile"]))
        if req.get("latin") and not req.get("translation"):
            row.append(Button.url("🌐 Перевод", "https://translate.google.com/?sl=auto&tl=ru&op=translate&text="
                                  + urllib.parse.quote(req["text"][:1000])))
        if row:
            buttons.append(row)
        buttons.append([Button.inline(f"📋 {ROLE_SHORT[r]}", f"r:{rid}:{r}".encode()) for r in ROLES])
        buttons.append([Button.inline("✅ Ответил", f"done:{rid}".encode()),
                        Button.inline("✕ Отклонить", f"rej:{rid}".encode())])
        return "\n".join(lines), buttons

    async def send_card(self, req):
        text, buttons = self.card(req)
        try:
            msg = await self.bot.send_message(self.st["owner_id"], text, buttons=buttons,
                                              parse_mode="html", link_preview=False)
        except Exception as ex:
            log.info("Карточка №%s не отправилась: %s", req["id"], ex)
            plain = html.unescape(re.sub(r"<[^>]+>", "", text))
            msg = await self.bot.send_message(self.st["owner_id"], plain, buttons=buttons, link_preview=False)
        req["card"] = msg.id
        self.st.save()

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

    def helper_scripts(self, role):
        """Скрипты берутся из «Мониторинга», чтобы не вести их в двух местах."""
        try:
            data = json.loads(HELPER_STATE.read_text(encoding="utf-8"))
            return data.get("scripts", {}).get(role, [])
        except Exception:
            return []

    async def send_scripts(self, role):
        ids = []
        owner = self.st["owner_id"]
        for sc in self.helper_scripts(role):
            photo = sc.get("photo")
            if photo and (HELPER_MEDIA / photo).exists():
                m = await self.bot.send_file(owner, HELPER_MEDIA / photo, caption=sc.get("text") or None)
            else:
                m = await self.bot.send_message(owner, sc.get("text") or "(пусто)", link_preview=False)
            ids.append(m.id)
        return ids

    async def say(self, text, buttons=None):
        if self.st["owner_id"]:
            try:
                await self.bot.send_message(self.st["owner_id"], text, buttons=buttons,
                                            parse_mode="html", link_preview=False)
            except Exception as e:
                log.info("Сообщение не отправилось: %s", e)

    # ---------------------------------------------------------- обновление ключей

    async def token_worker(self):
        while True:
            await asyncio.sleep(60)
            for name, api in (("Threads", self.threads), ("Instagram", self.instagram)):
                try:
                    await api.refresh()
                except ApiError as e:
                    log.info("Ключ %s не обновился: %s", name, e)
            ig_left = self.st.secrets.get("fb_expires", 0) - time.time()
            if self.instagram.ready() and ig_left < 5 * 86400 and not self.st.get("ig_warned"):
                self.st["ig_warned"] = True
                await self.say("⚠️ Доступ к Instagram скоро закончится. Нажмите «Подключить» в разделе Instagram.",
                               buttons=[[Button.inline("Открыть Instagram", b"src:instagram")]])
            self.st.save()
            await asyncio.sleep(12 * 3600)

    # ---------------------------------------------------------- экраны

    def menu_buttons(self):
        n = len(self.st.pending())
        return [
            [Button.text(f"📥 Заявки ({n})", resize=True), Button.text("🔑 Слова")],
            [Button.text("Threads"), Button.text("Instagram"), Button.text("Reddit")],
            [Button.text("📍 Город"), Button.text("⚙️ Настройки")],
        ]

    async def show_menu(self, text="Главное меню"):
        await self.bot.send_message(self.st["owner_id"], text, buttons=self.menu_buttons(), parse_mode="html")

    def source_status(self, src):
        cfg = self.st[src]
        api = self.api(src)
        if not api.ready():
            state = "не подключён"
        elif not cfg["on"]:
            state = "выключен"
        elif self.st["errors"].get(src):
            state = "ошибка"
        else:
            state = "работает"
        return state

    def status_text(self):
        st = self.st
        lines = ["<b>Мониторинг соцсетей</b>", f"Город: {html.escape(st['active_city'])}", ""]
        for src, name in SOURCES.items():
            lines.append(f"{name}: {self.source_status(src)}")
        lines += ["", f"Новых заявок: {len(st.pending())}",
                  "Поиск: на паузе" if st["paused"] else "Поиск: работает"]
        return "\n".join(lines)

    def scr_requests(self):
        p = self.st.pending()
        if not p:
            return "📥 Новых заявок нет.", None
        lines = [f"<b>Новых заявок: {len(p)}</b>\n"]
        for r in p[-15:]:
            lines.append(f"№{r['id']} · {SOURCES[r['src']]} · {ROLE_SHORT[r['roles'][0]]}\n"
                         f"«{html.escape(r['text'][:80])}»\n")
        return "\n".join(lines), [[Button.inline("Показать карточки заново", b"req:again")],
                                  [Button.inline("Отклонить все", b"req:clear")]]

    def scr_source(self, src):
        st = self.st
        cfg = st[src]
        api = self.api(src)
        e = html.escape
        lines = [f"<b>{SOURCES[src]}</b>", f"Состояние: {self.source_status(src)}"]
        err = st["errors"].get(src)
        if err:
            lines.append(f"Ошибка: {e(err['text'])}")
        if src == "threads" and api.ready():
            lines.append(f"Аккаунт: @{e(st.secrets.get('threads_username') or '?')}")
            lines.append(f"Поисков за сутки: {st.used('threads_search')} из {THREADS_SEARCH_LIMIT}, "
                         f"профилей: {st.used('threads_profile')} из {PROFILE_LIMIT}")
        if src == "instagram":
            if api.ready():
                lines.append(f"Аккаунт: @{e(st.secrets.get('ig_username') or '?')}")
            lines.append(f"Хэштегов за неделю: {len(api.tags_this_week())} из {IG_TAG_LIMIT}")
        if cfg.get("last_check"):
            lines.append(f"Последняя проверка: {when(cfg['last_check'])}")
        lines.append(f"Проверка каждые {cfg['interval']} мин.")
        if src == "threads":
            per_day = len(st.city["terms"]) * 1440 // cfg["interval"]
            lines.append(f"Это до {per_day} поисков в сутки (лимит {THREADS_SEARCH_LIMIT}).")
        lines.append("")
        lines.append({"threads": "Бот ищет посты по фразам из списка «Что искать».",
                      "instagram": "Бот смотрит свежие посты (за сутки) по хэштегам. "
                                   "Автора Instagram не показывает, только ссылку на пост.",
                      "reddit": "Бот читает новые посты и комментарии в разделах (сабреддитах) из списка."}[src])

        what = {"threads": ("terms", "🔎 Что искать"), "instagram": ("hashtags", "# Хэштеги"),
                "reddit": ("subs", "🗂 Разделы")}[src]
        rows = [
            [Button.inline("⏻ Выключить" if cfg["on"] else "⏻ Включить", f"on:{src}".encode()),
             Button.inline("🔐 Подключить заново" if api.ready() else "🔐 Подключить", f"con:{src}".encode())],
            [Button.inline(f"{what[1]} ({len(st.city[what[0]])})", f"l:{what[0]}".encode())],
            [Button.inline(f"❓ Только вопросы: {'вкл' if cfg['only_questions'] else 'выкл'}", f"q:{src}".encode()),
             Button.inline(f"⏱ {cfg['interval']} мин", f"iv:{src}".encode())],
        ]
        if src in ("threads", "reddit"):
            rows.append([Button.inline(
                f"👤 Город по профилю: {'вкл' if cfg.get('use_profile', True) else 'выкл'}", f"pf:{src}".encode())])
        rows.append([Button.inline("▶️ Проверить сейчас", f"now:{src}".encode())])
        return "\n".join(lines), rows

    LISTS = {
        "terms": ("threads", "Что искать в Threads",
                  "Фразы для поиска. Лучше 2–3 слова: «барбер дананг», «посоветуйте парикмахера»."),
        "hashtags": ("instagram", "Хэштеги Instagram",
                     "Пишите без #. Помните: не больше 30 разных хэштегов в неделю."),
        "subs": ("reddit", "Разделы Reddit", "Название раздела без r/, например: danang"),
        "city_words": (None, "Слова нашего города",
                       "Если они есть в посте или профиле, заявка помечается 📍. Пишите начало слова: «данан»."),
        "other_city_words": (None, "Другие города",
                             "Если человек явно в другом городе, заявка пропускается."),
        "question_words": (None, "Слова-вопросы",
                           "Когда «Только вопросы» включено, заявка приходит, только если есть одно из этих слов."),
        "stop_words": (None, "🚫 Исключения", "Если такое слово есть в посте, он пропускается (реклама, вакансии)."),
        "barber": (None, ROLES["barber"], "Слова роли. Пишите начало слова: «стрижк» найдёт «стрижка», «стрижку»."),
        "colorist": (None, ROLES["colorist"], "Слова роли. Пишите начало слова: «окрашиван» найдёт «окрашивание», «окрашивания»."),
        "hairdresser": (None, ROLES["hairdresser"], "Слова роли. Пишите начало слова: «стрижк» найдёт «стрижка», «стрижку»."),
    }

    def list_ref(self, name):
        st = self.st
        if name in CITY_LISTS:
            return st.city.setdefault(name, [])
        if name in ROLES:
            return st["keywords"].setdefault(name, [])
        return st[name]

    def scr_list(self, name):
        _, title, hint = self.LISTS[name]
        words = self.list_ref(name)
        if name == "hashtags":
            shown = ", ".join("#" + w for w in words)
        else:
            shown = ", ".join(words)
        back = f"src:{self.LISTS[name][0]}" if self.LISTS[name][0] else ("city" if "city" in name else "words")
        rows = [[Button.inline("➕ Добавить", f"la:{name}".encode()), Button.inline("➖ Убрать", f"ld:{name}".encode())],
                [Button.inline("« Назад", back.encode())]]
        return f"<b>{html.escape(title)}</b>\n{html.escape(hint)}\n\n{html.escape(shown) or '(пусто)'}", rows

    def scr_words(self):
        st = self.st
        rows = [[Button.inline(f"{label} ({len(st['keywords'].get(r, []))})", f"l:{r}".encode())]
                for r, label in ROLES.items()]
        rows.append([Button.inline(f"❓ Слова-вопросы ({len(st['question_words'])})", b"l:question_words")])
        rows.append([Button.inline(f"🚫 Исключения ({len(st['stop_words'])})", b"l:stop_words")])
        return ("<b>Слова</b>\nОбщие для Threads, Instagram и Reddit.\n"
                "Заявка приходит, если в посте есть слово роли и нет исключений. "
                "Если у соцсети включено «Только вопросы», нужно ещё слово-вопрос."), rows

    def scr_city(self):
        st = self.st
        c = st.city
        rows = [
            [Button.inline(f"📍 Слова города ({len(c['city_words'])})", b"l:city_words")],
            [Button.inline(f"Другие города ({len(c['other_city_words'])})", b"l:other_city_words")],
            [Button.inline(f"❔ Заявки без города: {'скрыты' if st['hide_unknown'] else 'показываются'}", b"hideunk")],
            [Button.inline("🏙 Сменить или добавить город", b"cities")],
            [Button.inline("✏️ Переименовать город", b"cityname")],
        ]
        return (f"<b>Город: {html.escape(st['active_city'])}</b>\n"
                f"Threads: фраз {len(c['terms'])} · Instagram: хэштегов {len(c['hashtags'])} · "
                f"Reddit: разделов {len(c['subs'])}\n\n"
                "У каждого города свои фразы поиска, хэштеги, разделы Reddit и слова города. "
                "Слова ролей и исключения общие.\n\n"
                "Как бот понимает город: ищет слова города в посте, а если их нет, смотрит профиль автора "
                "(Threads: «о себе» и последние посты, только у кого от 100 подписчиков; Reddit: история автора).\n"
                "📍 город найден · ❔ не ясен · другой город: заявка пропускается."), rows

    def scr_cities(self):
        st = self.st
        rows = [[Button.inline(("✅ " if n == st["active_city"] else "") + n, f"cityset:{n}".encode())]
                for n in st["cities"]]
        rows.append([Button.inline("➕ Новый город", b"citynew")])
        rows.append([Button.inline("« Назад", b"city")])
        return ("<b>Города</b>\nНажмите на город, чтобы переключиться. Настройки других городов сохраняются.\n\n"
                "Новый город создаётся из текущего: в фразах поиска и хэштегах название города заменится на новое, "
                "разделы Reddit будут пустыми."), rows

    def make_city(self, name):
        """Новый город на основе текущего: заменяет название старого города на новое."""
        st = self.st
        old = st["active_city"]
        c = st.city
        old_words = [w for w in c["city_words"] if len(w) >= 4] + [old.lower()]
        new_low = name.lower()

        def swap(text, joined=False):
            t = text
            for w in sorted(set(old_words), key=len, reverse=True):
                t = re.sub(re.escape(w) + r"\w*", new_low.replace(" ", "") if joined else new_low, t, flags=re.I)
            return t

        latin = [w for w in old_words if re.search(r"[a-z]", w)]

        def convert(items, joined=False):
            # фразы с латинским названием старого города убираем: латиницей новый город пишется по-своему
            out = [swap(t, joined) for t in items if not any(normalize(w).replace(" ", "") in
                                                            normalize(t).replace(" ", "") for w in latin)]
            return list(dict.fromkeys(out))

        terms = convert(c["terms"])
        tags = convert(c["hashtags"], joined=True)
        other = [w for w in c["other_city_words"] if normalize(w) not in normalize(new_low)]
        other.append(old.lower())
        st["cities"][name] = {"city_words": [new_low], "other_city_words": other, "terms": terms,
                              "hashtags": tags, "subs": []}
        st["active_city"] = name
        st.save()

    def scr_settings(self):
        st = self.st
        rows = [[Button.inline("▶️ Продолжить поиск" if st["paused"] else "⏸ Пауза", b"set:pause")],
                [Button.inline(f"🌐 Перевод английских заявок: {'вкл' if st['translate'] else 'выкл'}", b"set:tr")]]
        return "<b>Настройки</b>\n\n" + self.status_text(), rows

    # ---------------------------------------------------------- сообщения владельца

    async def on_message(self, event):
        st = self.st
        if not event.is_private:
            return
        sender = await event.get_sender()
        if st["owner_id"] is None and (getattr(sender, "username", "") or "").lower() == self.owner_username:
            st["owner_id"] = sender.id
            st.save()
            await self.show_menu("Привет! Здесь будут заявки из Threads, Instagram и Reddit.\n\n"
                                 + self.status_text() + "\n\nНачните с кнопки <b>Threads</b> → «Подключить».")
            return
        if sender.id != st["owner_id"]:
            await event.reply("Это личный бот.")
            return
        text = (event.raw_text or "").strip()
        screens = {"📥 Заявки": self.scr_requests, "🔑 Слова": self.scr_words, "📍 Город": self.scr_city,
                   "⚙️ Настройки": self.scr_settings, "Threads": lambda: self.scr_source("threads"),
                   "Instagram": lambda: self.scr_source("instagram"), "Reddit": lambda: self.scr_source("reddit")}
        for label, screen in screens.items():
            if text.startswith(label):
                st["await"] = None
                st.save()
                body, buttons = screen()
                await event.respond(body, buttons=buttons, parse_mode="html", link_preview=False)
                return
        if text in ("/start", "/menu", "Меню"):
            st["await"] = None
            st.save()
            await self.show_menu(self.status_text())
            return
        wait = st["await"]
        if not wait:
            await self.show_menu("Выберите раздел кнопками внизу.")
            return
        await self.handle_input(event, wait, text)

    async def ask(self, event, wait, prompt):
        self.st["await"] = wait
        self.st.save()
        await self.bot.send_message(self.st["owner_id"], prompt, parse_mode="html", link_preview=False,
                                    buttons=[[Button.inline("Отмена", b"cancel")]])

    async def handle_input(self, event, wait, text):
        st = self.st
        a = wait["a"]
        st["await"] = None
        st.save()
        sec = st.secrets

        if a in ("list_add", "list_del"):
            name = wait["name"]
            words = self.list_ref(name)
            for w in split_words(text):
                if name == "hashtags":
                    w = w.lstrip("#").replace(" ", "")
                if name == "subs":
                    w = w.removeprefix("r/").removeprefix("/r/").strip("/")
                if a == "list_add" and w not in words:
                    words.append(w)
                elif a == "list_del" and w in words:
                    words.remove(w)
            st.save()
            body, buttons = self.scr_list(name)
            await event.respond("✅ Готово.\n\n" + body, buttons=buttons, parse_mode="html")

        elif a == "city_name":
            name = text.strip()[:40]
            if name and name not in st["cities"]:
                st["cities"][name] = st["cities"].pop(st["active_city"])
                st["active_city"] = name
                st.save()
            body, buttons = self.scr_city()
            await event.respond(body, buttons=buttons, parse_mode="html")

        elif a == "city_new":
            name = text.strip()[:40]
            if not name or name in st["cities"]:
                await event.respond("Такой город уже есть или название пустое.")
                return
            self.make_city(name)
            body, buttons = self.scr_city()
            await event.respond(f"✅ Город «{html.escape(name)}» создан и включён.\n"
                                "Обязательно добавьте: в «Слова города» английское название и районы, "
                                "в Threads фразы на английском (например, barber nha trang), "
                                "в Instagram английские хэштеги, в Reddit разделы города. "
                                "Если новый город есть в «Другие города», уберите его оттуда.\n\n" + body, buttons=buttons, parse_mode="html")

        elif a == "secret":
            # пошаговый ввод ключей: wait["keys"] — что спросить, wait["i"] — номер шага
            keys, i = wait["keys"], wait["i"]
            if not text:
                st["await"] = wait
                st.save()
                await event.respond("Пришлите текстом.")
                return
            sec[keys[i][0]] = text.strip()
            st.save_secrets()
            try:
                await event.delete()   # не оставлять ключ в переписке
            except Exception:
                pass
            if i + 1 < len(keys):
                await self.ask(event, {**wait, "i": i + 1}, keys[i + 1][1])
            else:
                await self.after_secrets(event, wait["src"])

        elif a == "code":
            src = wait["src"]
            code = extract_code(text)
            if not code:
                await event.respond("Не вижу код. Нажмите «Подключить» ещё раз.")
                return
            await event.respond("Проверяю...")
            try:
                name = await self.api(src).connect(code)
                st["errors"].pop(src, None)
                st["ig_warned"] = False
                st.save()
                await event.respond(f"✅ {SOURCES[src]} подключён: @{html.escape(str(name))}\n"
                                    "Первая проверка начнётся через минуту.", parse_mode="html")
                asyncio.create_task(self.delayed_check(src))
            except ApiError as e:
                await event.respond(f"⚠️ Не получилось: {html.escape(str(e))}\n\n"
                                    "Нажмите «Подключить» и попробуйте ещё раз. Код действует 1 час и только один раз.",
                                    parse_mode="html")

    async def delayed_check(self, src):
        await asyncio.sleep(60)
        self.wake[src].set()

    SECRET_STEPS = {
        "threads": [("threads_app_id", "Пришлите <b>Threads App ID</b> (цифры).\n"
                     "Где взять: developers.facebook.com → ваше приложение → Use cases → Access the Threads API → Settings."),
                    ("threads_app_secret", "Теперь пришлите <b>Threads App Secret</b> (там же, кнопка Show).\n"
                     "Я сразу удалю ваше сообщение из чата.")],
        "instagram": [("fb_app_id", "Пришлите <b>App ID</b> второго приложения (для Instagram).\n"
                       "Где взять: developers.facebook.com → приложение → App settings → Basic."),
                      ("fb_app_secret", "Теперь пришлите <b>App Secret</b> (там же, кнопка Show).\n"
                       "Я сразу удалю ваше сообщение из чата.")],
        "reddit": [("reddit_user", "Пришлите ваш <b>ник в Reddit</b> (без u/)."),
                   ("reddit_id", "Пришлите <b>client ID</b> приложения Reddit.\n"
                    "Где взять: reddit.com/prefs/apps → ваше приложение → строка под словами «personal use script»."),
                   ("reddit_secret", "Теперь пришлите <b>secret</b> (там же).\nЯ сразу удалю ваше сообщение из чата.")],
    }

    async def start_connect(self, event, src):
        sec = self.st.secrets
        need = {"threads": ("threads_app_id", "threads_app_secret"), "instagram": ("fb_app_id", "fb_app_secret"),
                "reddit": ("reddit_id", "reddit_secret")}[src]
        if all(sec.get(k) for k in need):
            await self.after_secrets(event, src)
        else:
            await self.ask(event, {"a": "secret", "src": src, "keys": self.SECRET_STEPS[src], "i": 0},
                           self.SECRET_STEPS[src][0][1])

    async def after_secrets(self, event, src):
        st = self.st
        if src == "reddit":
            try:
                await self.reddit.auth(force=True)
                st["errors"].pop("reddit", None)
                st.save()
                await self.say("✅ Reddit подключён. Первая проверка через минуту.")
                asyncio.create_task(self.delayed_check("reddit"))
            except ApiError as e:
                await self.say(f"⚠️ Reddit не пустил: {html.escape(str(e))}\n"
                               "Проверьте ID и secret: нажмите «Ключи заново» в разделе Reddit.",
                               buttons=[[Button.inline("Ключи заново", b"keys:reddit")]])
            return
        link = self.api(src).auth_link()
        await self.ask(event, {"a": "code", "src": src},
                       f"1. Нажмите кнопку ниже и разрешите доступ{' (вход в Threads)' if src == 'threads' else ' (вход через Facebook, выберите страницу и Instagram)'}.\n"
                       "2. Откроется страница с кодом. Нажмите «Скопировать».\n"
                       "3. Пришлите код сюда.")
        await self.bot.send_message(st["owner_id"], "Ссылка для входа:", buttons=[
            [Button.url(f"Войти в {SOURCES[src]}", link)],
            [Button.inline("Ввести ключи приложения заново", f"keys:{src}".encode())]])

    # ---------------------------------------------------------- кнопки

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
                await event.edit(body, buttons=buttons, parse_mode="html", link_preview=False)
            except Exception:
                await event.respond(body, buttons=buttons, parse_mode="html", link_preview=False)

        if cmd == "r":
            rid, role = arg.split(":")
            req = st.request(int(rid))
            if not self.helper_scripts(role):
                await event.answer("Для этой роли нет скриптов. Добавьте их в боте «Мониторинг» → ✏️ Скрипты.", alert=True)
                return
            await event.answer("Скопируйте текст ниже")
            ids = await self.send_scripts(role)
            if req:
                req["extra"] = req.get("extra", []) + ids
                st.save()
        elif cmd in ("done", "rej"):
            req = st.request(int(arg))
            if req:
                if cmd == "done" and req.get("author"):
                    st["contacted"][f"{req['src']}:{req['author'].lower()}"] = int(time.time())
                await self.close_request(req, "done" if cmd == "done" else "rejected")
            await event.answer(f"{'Отмечено' if cmd == 'done' else 'Убрано'}. Новых заявок: {len(st.pending())}")
        elif data == "req:clear":
            for r in st.pending():
                await self.close_request(r, "rejected")
            await event.answer("Все заявки убраны")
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

        elif cmd == "src":
            await show(self.scr_source(arg))
        elif cmd == "on":
            st[arg]["on"] = not st[arg]["on"]
            st.save()
            if st[arg]["on"]:
                self.wake[arg].set()
            await event.answer("Включено" if st[arg]["on"] else "Выключено")
            await show(self.scr_source(arg))
        elif cmd == "q":
            st[arg]["only_questions"] = not st[arg]["only_questions"]
            st.save()
            await event.answer()
            await show(self.scr_source(arg))
        elif cmd == "pf":
            st[arg]["use_profile"] = not st[arg].get("use_profile", True)
            st.save()
            await event.answer()
            await show(self.scr_source(arg))
        elif cmd == "iv":
            cur = st[arg]["interval"]
            nxt = next((x for x in INTERVALS if x > cur), INTERVALS[0])
            if arg == "threads":
                while len(st.city["terms"]) * 1440 / nxt > THREADS_SEARCH_LIMIT and nxt < INTERVALS[-1]:
                    nxt = next(x for x in INTERVALS if x > nxt)
            st[arg]["interval"] = nxt
            st.save()
            await event.answer(f"Проверка каждые {nxt} мин")
            await show(self.scr_source(arg))
        elif cmd == "now":
            if not self.api(arg).ready():
                await event.answer("Сначала нажмите «Подключить»", alert=True)
                return
            await event.answer("Проверяю, это займёт до пары минут")

            async def go(src=arg):
                n = await self.check(src, manual=True)
                if n is not None:
                    await self.say(f"{SOURCES[src]}: проверка закончена, новых заявок {n}.")
            asyncio.create_task(go())
        elif cmd == "con":
            await event.answer()
            await self.start_connect(event, arg)
        elif cmd == "keys":
            await event.answer()
            await self.ask(event, {"a": "secret", "src": arg, "keys": self.SECRET_STEPS[arg], "i": 0},
                           self.SECRET_STEPS[arg][0][1])

        elif cmd == "l":
            await show(self.scr_list(arg))
        elif cmd in ("la", "ld"):
            await event.answer()
            what = "добавить" if cmd == "la" else "убрать"
            await self.ask(event, {"a": "list_add" if cmd == "la" else "list_del", "name": arg},
                           f"Напишите, что {what}, через запятую или каждое с новой строки.")
        elif data == "words":
            await show(self.scr_words())
        elif data == "city":
            await show(self.scr_city())
        elif data == "cityname":
            await event.answer()
            await self.ask(event, {"a": "city_name"}, "Напишите новое название города, например: Дананг")
        elif data == "cities":
            await show(self.scr_cities())
        elif cmd == "cityset":
            if arg in st["cities"]:
                st["active_city"] = arg
                st.save()
                await event.answer(f"Включён город {arg}")
            await show(self.scr_cities())
        elif data == "citynew":
            await event.answer()
            await self.ask(event, {"a": "city_new"},
                           "Напишите название нового города, как его пишут по-русски. Например: Нячанг\n"
                           "Потом в «Слова города» добавьте английский вариант и районы.")
        elif data == "hideunk":
            st["hide_unknown"] = not st["hide_unknown"]
            st.save()
            await event.answer()
            await show(self.scr_city())
        elif data == "set:pause":
            st["paused"] = not st["paused"]
            st.save()
            if not st["paused"]:
                for ev in self.wake.values():
                    ev.set()
            await event.answer("Поиск на паузе" if st["paused"] else "Поиск продолжается")
            await show(self.scr_settings())
        elif data == "set:tr":
            st["translate"] = not st["translate"]
            st.save()
            await event.answer("Перевод включён" if st["translate"] else "Перевод выключен")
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

def setup():
    print("\n=== Настройка бота «Мониторинг соцсетей» ===\n")
    load_env(SOCIAL_ENV)
    load_env(ENV_FILE)
    if not (os.environ.get("TG_API_ID") and os.environ.get("TG_API_HASH") and os.environ.get("OWNER")):
        sys.exit("Не нашёл ключи «Мониторинга» (.env). Этот бот ставится в ту же папку, что и app.py.")
    if os.environ.get("SOCIAL_BOT_TOKEN"):
        print("Код бота уже сохранён.")
        return
    print("Код НОВОГО бота выдаёт @BotFather после команды /newbot.")
    print("Это должен быть другой бот, не тот, что у «Мониторинга».")
    token = input("Код (token) нового бота: ").strip()
    if token == os.environ.get("BOT_TOKEN"):
        sys.exit("Это код старого бота. Создайте новый в @BotFather и запустите настройку ещё раз.")
    SOCIAL_ENV.write_text(f"SOCIAL_BOT_TOKEN={token}\n", encoding="utf-8")
    os.chmod(SOCIAL_ENV, 0o600)
    print("✅ Сохранено.")


async def run():
    load_env(SOCIAL_ENV)
    load_env(ENV_FILE)
    if not os.environ.get("SOCIAL_BOT_TOKEN"):
        sys.exit("Нет кода бота. Запустите: venv/bin/python social.py setup")
    store = Store()
    bot = TelegramClient(str(DATA / "bot"), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await bot.start(bot_token=os.environ["SOCIAL_BOT_TOKEN"])
    s = Social(bot, store, os.environ["OWNER"])
    bot.add_event_handler(s.on_message, events.NewMessage(incoming=True))
    bot.add_event_handler(s.on_button, events.CallbackQuery())
    for src in SOURCES:
        asyncio.create_task(s.source_worker(src))
    asyncio.create_task(s.token_worker())
    if store["owner_id"]:
        await s.show_menu("🔄 Бот перезапущен.\n\n" + s.status_text())
    log.info("Мониторинг соцсетей работает")
    await bot.run_until_disconnected()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        setup()
    else:
        asyncio.run(run())
