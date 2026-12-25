"""Бот онлайн-записи Вадима: Telegram-бот + мини-приложение.

python app.py setup   спросить код бота и адрес, сохранить в .env.booking
python app.py owner   выдать новую ссылку «сделать меня хозяином»
python app.py         работать
"""
import asyncio, hashlib, hmac, html, json, logging, os, re, secrets, sqlite3, sys, time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote
from zoneinfo import ZoneInfo

import export
import gcal

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("BOOKING_DATA", ROOT / "data"))
ENV_FILE = Path(os.environ.get("BOOKING_ENV", ROOT / ".env.booking"))
TG_API = os.environ.get("BOOKING_TG_API", "https://api.telegram.org")
PORT = int(os.environ.get("BOOKING_PORT", "8095"))
log = logging.getLogger("booking")

WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря"]
WD_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December"]
RU_CODES = ("ru", "uk", "be", "kk", "ky", "uz", "tg", "hy", "az", "ka")   # кому по умолчанию показываем русский
# Постоянные слова бота в чате. Названия услуг и тексты Вадима переводятся в кабинете (kv «en»).
SAY = {
    "короткие волосы": "short hair", "средние волосы": "medium hair", "длинные волосы": "long hair",
    "Записаться": "Book", "Мои записи": "My bookings", "Запись": "Booking", "Адрес салона": "Salon address",
    "Связаться с Вадимом": "Message Vadim", "Всё в силе": "I’ll be there", "Записаться снова": "Book again",
    "Выбрать другое время": "Choose another time", "Спасибо, жду вас!": "Thank you, see you!",
    "Не присылать новости": "Stop news messages",
    "Больше не пришлю новостей. Напоминания о записи останутся.": "No more news. Booking reminders will still come.",
    "Эта кнопка больше не работает": "This button no longer works",
    "Этот чат ведёт бот, поэтому сообщения здесь я не читаю. Записаться можно по кнопке.":
        "This chat is run by a bot, so I don’t read messages here. Use the button to book.",
    "Запись перенесена.": "Your booking has been moved.", "Было": "Was", "Стало": "Now",
    "Запись отменена": "Booking cancelled", "К сожалению, запись отменена": "Unfortunately, your booking has been cancelled",
}
LENGTHS = ["короткие волосы", "средние волосы", "длинные волосы"]
# Как далеко зашёл человек за день: открыл запись, выбрал услугу, увидел цену, смотрел время, дошёл до проверки.
SEEN_OPEN, SEEN_LAST = 1, 5
VISITS_KEEP = 400    # сколько дней храним, кто заходил
VISIT_GAP = timedelta(minutes=30)   # вернулся позже чем через полчаса: это новый заход
MAX_ACTIVE = 3       # будущих записей у одного клиента
WEB_PER_IP, WEB_PER_DAY = 5, 25   # записей и просьб по ссылке без Telegram за сутки: из одной сети и всего
WEB_CALLS = 90       # обращений в минуту из одной сети без Telegram
WA_LIMIT = 1900      # длиннее ссылку на кнопке Telegram может не принять
MAX_REQUESTS = 3     # неразобранных просьб «другое время» у одного клиента


class Oops(Exception):
    """Ошибка, текст которой показываем человеку."""


# ---------------------------------------------------------------- настройки и база

def read_env():
    env = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def write_env(env):
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in env.items())


SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS days(date TEXT PRIMARY KEY, start INT, end INT, color_end INT);
CREATE TABLE IF NOT EXISTS blocks(id INTEGER PRIMARY KEY, date TEXT, start INT, end INT, note TEXT);
CREATE TABLE IF NOT EXISTS bookings(
  id INTEGER PRIMARY KEY, date TEXT, start INT, end INT, title TEXT, price TEXT, kind TEXT, complex INT,
  variant TEXT, tg_id INT, username TEXT, name TEXT, contact TEXT, comment TEXT,
  status TEXT DEFAULT 'active', reminded INT DEFAULT 0, confirmed INT DEFAULT 0, created TEXT);
CREATE INDEX IF NOT EXISTS bk_date ON bookings(date, status);
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY, tg_id INT, username TEXT, name TEXT, contact TEXT, variant TEXT, title TEXT,
  text TEXT, status TEXT DEFAULT 'new', created TEXT);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY, method TEXT, payload TEXT, tries INT DEFAULT 0, next_at REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS visits(
  tg_id INT, date TEXT, step INT, services TEXT DEFAULT '', name TEXT, username TEXT, PRIMARY KEY(tg_id, date));
CREATE TABLE IF NOT EXISTS mailings(
  id INTEGER PRIMARY KEY, created TEXT, text TEXT, total INT, sent INT DEFAULT 0, failed INT DEFAULT 0, people TEXT);
CREATE TABLE IF NOT EXISTS muted(tg_id INTEGER PRIMARY KEY, created TEXT);
CREATE TABLE IF NOT EXISTS langs(tg_id INTEGER PRIMARY KEY, lang TEXT);
CREATE TABLE IF NOT EXISTS guests(tg_id INTEGER PRIMARY KEY, token TEXT, phone TEXT);
"""


def with_sums(services):
    """Вариант из двух услуг без своей цены получает сумму их цен: стрижка + окрашивание."""
    services = json.loads(json.dumps(services))
    byid = {v["id"]: v for s in services for v in s["variants"]}

    def price(v, i):
        return (v["prices"][i], v["prices_to"][i]) if v["by_length"] else (v["price"], v["price_to"])

    def total(parts, i):
        pairs = [(*price(v, i), v["from"]) for v in parts]
        if any(lo is None for lo, _, _ in pairs):
            return None, None
        open_ = any(hi is None and from_ for _, hi, from_ in pairs)
        return sum(lo for lo, _, _ in pairs), None if open_ else sum(lo if hi is None else hi for lo, hi, _ in pairs)

    for v in byid.values():
        parts = [byid.get(x) for x in v["sum_of"]]
        own = [x for x in (v["prices"] if v["by_length"] else [v["price"]]) if x is not None]
        if not parts or None in parts or own or any(x["sum_of"] for x in parts) or not v["by_length"] and any(x["by_length"] for x in parts):
            continue
        if v["by_length"]:
            v["prices"], v["prices_to"] = map(list, zip(*[total(parts, i) for i in range(3)]))
        else:
            v["price"], v["price_to"] = total(parts, 0)
        v["from"] = v["auto"] = True
    return services


OLD_DURS = {("women9", 330), ("women6", 330), ("blond2", 330), ("contour2", 330)}     # время до прайса 25.12.2026
OLD_HELLO = "Здравствуйте! Здесь можно записаться ко мне на стрижку или окрашивание. Нажмите кнопку, выберите услугу и удобное время."
PREPS = ("complex", "blond")   # какие тексты подготовки волос бывают: text_prep_<имя> в настройках


class Store:
    def __init__(self):
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / "photos").mkdir(exist_ok=True)
        os.chmod(DATA, 0o700)
        self.db = sqlite3.connect(DATA / "booking.db", timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA + gcal.SCHEMA)
        base = json.loads((ROOT / "defaults.json").read_text("utf-8"))
        self.base_en = base["en"]
        for k in ("sections", "services", "works"):
            if self.get(k) is None:
                self.set(k, base[k])
        self.set("settings", {**base["settings"], **(self.get("settings") or {})})
        self.upgrade()

    def upgrade(self):
        """Доводит данные прошлой версии до текущей: раздел «Барберинг», цены окрашиваний по длине волос."""
        base = json.loads((ROOT / "defaults.json").read_text("utf-8"))
        sections = self.get("sections")
        if "barber" not in [s["id"] for s in sections]:
            self.set("sections", sections + [s for s in base["sections"] if s["id"] == "barber"])
            services = self.get("services")
            for s in services:
                if s["id"] == "men":
                    s["section"] = "barber"
            self.set("services", services)
        services = self.get("services")
        if "consult" not in [s["id"] for s in services]:
            services += [s for s in base["services"] if s["id"] == "consult"]
            self.set("services", services)
        if any("by_length" not in v for s in services for v in s["variants"]):
            for s in services:
                for v in s["variants"]:
                    v.setdefault("by_length", v["kind"] == "color" and s["id"] != "men")
                    v.setdefault("prices", [None] * 3)
            self.set("services", services)
        if any("price_to" not in v for s in services for v in s["variants"]):
            for s in services:
                for v in s["variants"]:
                    v.setdefault("price_to", None)
                    v.setdefault("prices_to", [None] * 3)
            self.set("services", services)
        if any("sum_of" not in v for s in services for v in s["variants"]):
            for s in services:
                for v in s["variants"]:
                    v.setdefault("sum_of", [])
            self.set("services", services)
        if any("prep" not in v for s in services for v in s["variants"]):
            for s in services:
                for v in s["variants"]:
                    v.setdefault("prep", "complex" if v["complex"] else "")
            self.set("services", services)
        if any("note" not in s for s in services):      # прайс от 25.12.2026: вписываем только то, что ещё пустое
            fresh = {v["id"]: v for s in base["services"] for v in s["variants"]}
            for s in services:
                s.setdefault("note", next((x["note"] for x in base["services"] if x["id"] == s["id"]), ""))
                for v in s["variants"]:
                    v.setdefault("durs", None)
                    b = fresh.get(v["id"])
                    if not b or any(x is not None for x in [v["price"], *v["prices"]]):
                        continue
                    v.update({k: b[k] for k in ("price", "price_to", "prices", "prices_to", "by_length", "from")})
                    if (v["id"], v["dur"]) in OLD_DURS or v["dur"] == b["dur"]:
                        v.update(dur=b["dur"], durs=b["durs"])
                for e in s.get("extras", []):
                    if e["id"] == "wax" and e["price"] is None:
                        e["price"] = 150000
            self.set("services", services)
            if self.cfg["text_hello"] == OLD_HELLO:
                self.set("settings", {**self.cfg, "text_hello": base["settings"]["text_hello"]})
        if any("extras" not in s for s in services):
            for s in services:
                s.setdefault("extras", [])
            self.set("services", services)
        if "length" not in [r["name"] for r in self.rows("PRAGMA table_info(requests)")]:
            self.run("ALTER TABLE requests ADD COLUMN length INT")
        if "extras" not in [r["name"] for r in self.rows("PRAGMA table_info(requests)")]:
            self.run("ALTER TABLE requests ADD COLUMN extras TEXT DEFAULT ''")
        if "title_en" not in [r["name"] for r in self.rows("PRAGMA table_info(bookings)")]:
            self.run("ALTER TABLE bookings ADD COLUMN title_en TEXT DEFAULT ''")
        if "opens" not in [r["name"] for r in self.rows("PRAGMA table_info(visits)")]:
            self.run("ALTER TABLE visits ADD COLUMN opens INT DEFAULT 1")
            self.run("ALTER TABLE visits ADD COLUMN last TEXT DEFAULT ''")
        have = [r["name"] for r in self.rows("PRAGMA table_info(bookings)")]
        for k in ("gid", "gsig", "gask"):       # событие в Google; что туда отправили; о чём уже спросили Вадима
            if k not in have:
                self.run(f"ALTER TABLE bookings ADD COLUMN {k} TEXT DEFAULT ''")
        if "mailing" not in [r["name"] for r in self.rows("PRAGMA table_info(outbox)")]:
            self.run("ALTER TABLE outbox ADD COLUMN mailing INT")
        if "insta" not in [r["name"] for r in self.rows("PRAGMA table_info(visits)")]:
            self.run("ALTER TABLE visits ADD COLUMN insta TEXT DEFAULT ''")    # когда ушёл в Instagram
            self.run("ALTER TABLE visits ADD COLUMN back INT DEFAULT 0")       # вернулся после этого к записи
            self.run("ALTER TABLE visits ADD COLUMN wrote TEXT DEFAULT ''")    # когда нажал «Связаться с Вадимом»
        if "paid" not in [r["name"] for r in self.rows("PRAGMA table_info(bookings)")]:
            self.run("ALTER TABLE bookings ADD COLUMN due INT")     # точная цена, если она одна, без «от» и «до»
            self.run("ALTER TABLE bookings ADD COLUMN paid INT")    # сколько клиент заплатил, вписывает Вадим

    def seen(self, user, step, service=None):
        """Отмечает, что человек заходил сегодня: одна строка на человека в день, шаг только растёт."""
        name = " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()[:100]
        day = self.now().date().isoformat()
        r = self.one("SELECT * FROM visits WHERE tg_id=? AND date=?", user["id"], day) or {"step": 0, "services": "", "opens": 0, "last": ""}
        now = self.now()
        # Новый заход: человек вернулся после перерыва. Обновление страницы и переходы внутри записи не считаем.
        fresh = not r["last"] or now - datetime.fromisoformat(r["last"]) > VISIT_GAP
        looked = r["services"].split(",") if r["services"] else []
        if service and service not in looked:
            looked.append(service)
        self.run("INSERT OR IGNORE INTO visits(tg_id,date) VALUES(?,?)", user["id"], day)
        self.run("UPDATE visits SET step=?,services=?,name=?,username=?,opens=?,last=?,back=(insta!='') WHERE tg_id=? AND date=?",
                 max(step, r["step"] or 0), ",".join(looked), name, user.get("username") or "", r["opens"] + fresh,
                 now.isoformat(timespec="seconds"), user["id"], day)

    def tapped(self, user, what):
        """Нажал на Instagram или «Связаться», либо вернулся к записи после Instagram."""
        now = self.now()
        q = {"insta": "insta=?,back=0", "back": "back=(insta!=''),last=?", "write": "wrote=?"}[what]
        self.run(f"UPDATE visits SET {q} WHERE tg_id=? AND date=?", now.isoformat(timespec="seconds"), user["id"], now.date().isoformat())

    # -------- язык клиента

    @property
    def english(self):
        """Перевод текстов Вадима: {русский текст: английский}. Правки из кабинета важнее готовых."""
        return {k: v for k, v in {**self.base_en, **(self.get("en") or {})}.items() if v}

    def tr(self, s, lang):
        return self.english.get(s) or SAY.get(s, s) if lang == "en" else s

    def lang(self, uid):
        r = self.one("SELECT lang FROM langs WHERE tg_id=?", uid)
        return r["lang"] if r else "ru"

    def meet(self, user):
        """Язык клиента. При первом знакомстве берём язык его Telegram, потом он выбирает сам."""
        code = str(user.get("language_code") or "ru").lower().split("-")[0]
        self.run("INSERT OR IGNORE INTO langs VALUES(?,?)", user["id"], "ru" if code in RU_CODES else "en")
        return self.lang(user["id"])

    def get(self, k, default=None):
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def set(self, k, v):
        with self.db:
            self.db.execute("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                            (k, json.dumps(v, ensure_ascii=False)))

    def rows(self, sql, *a):
        return [dict(r) for r in self.db.execute(sql, a)]

    def one(self, sql, *a):
        r = self.db.execute(sql, a).fetchone()
        return dict(r) if r else None

    def run(self, sql, *a):
        with self.db:
            return self.db.execute(sql, a).lastrowid

    def replace_all(self, table, rows):
        """Меняет всё содержимое таблицы за один раз."""
        with self.db:
            self.db.execute(f"DELETE FROM {table}")
            if rows:
                self.db.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(rows[0]))})", rows)

    @property
    def cfg(self):
        return self.get("settings")

    def now(self):
        return datetime.now(ZoneInfo(self.cfg["timezone"])).replace(tzinfo=None)

    def variant(self, vid, only_active=True, length=None, need_length=False, extras=None):
        """Вариант услуги вместе с добавками: общее время, название и цена."""
        ids = extras or []
        if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
            raise Oops("Выберите услуги заново.")
        for s in with_sums(self.get("services")):
            for v in s["variants"]:
                if v["id"] == vid and (s["active"] or not only_active):
                    base = s["variants"][0]["name"].lower().startswith("только ")
                    plain = len(s["variants"]) == 1 or v["name"].lower().startswith("только ")
                    price, top = v["price"], v["price_to"]
                    if v["by_length"] and need_length:
                        if isinstance(length, bool) or length not in (0, 1, 2):
                            raise Oops("Выберите длину волос.")
                        price, top = v["prices"][length], v["prices_to"][length]
                    from_, dur = v["from"], v["dur"]
                    if v["durs"] and v["by_length"] and not isinstance(length, bool) and length in (0, 1, 2):
                        dur = v["durs"][length]      # длину ещё не выбрали: берём самое долгое время
                    added = [e for e in s["extras"] if e["id"] in ids]
                    if len(added) < len(set(ids)):
                        raise Oops("Этой услуги уже нет. Откройте запись заново.")
                    for e in added:
                        dur += e["dur_color"] if v["kind"] == "color" else e["dur"]
                        if price is not None:
                            price += e["price"] or 0
                            top = top + (e["price"] or 0) if top is not None else None
                            from_ = from_ or e["price"] is None  # цена добавки не указана: честно пишем «от»
                    if any(e["price"] is None for e in added):
                        top = None

                    def title(lang):
                        t = self.tr(s["name"], lang)
                        if not plain:
                            t += (" + " if base else " · ") + self.tr(v["name"], lang).lower()
                        if v["by_length"] and need_length:
                            t += ", " + self.tr(LENGTHS[length], lang)
                        return t + "".join(" + " + self.tr(e["name"], lang).lower() for e in added)
                    return {**v, "dur": dur, "title": title("ru"), "title_en": title("en"),
                            "due": price if top == price or top is None and not from_ else None, "price_text": self.price(price, from_, top)}
        raise Oops("Этой услуги уже нет. Откройте запись заново.")

    def price(self, price, from_, top=None):
        """«650 000 ₫», «от 650 000 ₫» или «1 000 000 – 1 400 000 ₫», если указана цена «до»."""
        if price is None:
            return ""
        text = f"{price:,}"
        if top is not None and top > price:
            text += f" – {top:,}"
        elif from_ and top is None:
            text = "от " + text
        return text.replace(",", " ") + " " + self.cfg["currency"]


# ---------------------------------------------------------------- время

def hm(m):
    return f"{m // 60}:{m % 60:02d}"


def day_ru(d, lang="ru"):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    if lang == "en":
        return f"{WD_EN[d.weekday()]}, {d.day} {MONTHS_EN[d.month - 1]}"
    return f"{WD[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}"


def norm_date(s):
    try:
        return date.fromisoformat(s).isoformat()
    except (ValueError, TypeError):
        raise Oops("Неверная дата.")


def day_data(st, d, skip=None):
    row = st.one("SELECT * FROM days WHERE date=?", d)
    if not row:
        return None
    closed, own, full = gcal.google_day(st, d)
    if closed:
        return None
    return {
        "start": row["start"], "end": row["end"], "color_end": row["color_end"],
        "bookings": st.rows("SELECT start,end,kind,complex FROM bookings WHERE date=? AND status='active' AND id<>?",
                            d, skip or 0) + [gcal.as_booking(r) for r in own],
        "blocks": [(b["start"], b["end"]) for b in st.rows("SELECT * FROM blocks WHERE date=?", d)] + full,
    }


def day_offers(st, d, variant, skip=None):
    from slots import offers
    now = st.now()
    ahead = (date.fromisoformat(d) - now.date()).days
    cfg = st.cfg
    if ahead < 0 or ahead > cfg["horizon_days"]:
        return None, []
    day = day_data(st, d, skip)
    if not day:
        return None, []
    # «Не раньше чем через час» действует и после полуночи, поэтому считаем от начала дня d.
    soonest = now.hour * 60 + now.minute + cfg["lead_minutes"] - ahead * 1440
    return day, offers(day, variant, ahead, max(0, soonest))


def overlaps(st, d, start, end, skip=None):
    return st.one("SELECT * FROM bookings WHERE date=? AND status='active' AND id<>? AND start<? AND end>?",
                  d, skip or 0, end, start)


def client_can_change(st, b):
    return b["status"] == "active" and st.now().date().isoformat() < b["date"]


def remind_state(st, d):
    """1, если напоминание для этой даты уже поздно слать (записались после 20:30 накануне)."""
    now = st.now()
    when = datetime.fromisoformat(d) - timedelta(days=1) + timedelta(minutes=st.cfg["remind_at"])
    return int(now >= when)


# ---------------------------------------------------------------- тексты

def for_client(b, lang):
    """Запись глазами клиента: название и цена на его языке."""
    if lang != "en":
        return b
    return {**b, "title": b["title_en"] or b["title"], "price": re.sub(r"^от ", "from ", b["price"] or "")}


def fill(st, tpl, b, lang="ru"):
    """Подставляет данные; строки, где данные пустые (нет цены или адреса), убирает."""
    tpl, b = st.tr(tpl, lang), for_client(b, lang)
    vals = {"имя": b["name"], "услуга": b["title"], "дата": day_ru(b["date"], lang),
            "время": f'{hm(b["start"])}–{hm(b["end"])}', "начало": hm(b["start"]),
            "цена": b["price"], "адрес": st.tr(st.cfg["address"], lang)}
    out = []
    for line in tpl.split("\n"):
        keys = re.findall(r"\{(\w+)\}", line)
        new = re.sub(r"\{(\w+)\}", lambda m: vals.get(m[1], m[0]) or "", line)
        if keys and not re.search(r"\w", new):
            continue
        out.append(new)
    return "\n".join(out).strip()


def who(b):
    s = html.escape(b["name"] or "Без имени")
    if (b.get("tg_id") or 0) > 0:
        s = f'<a href="tg://user?id={b["tg_id"]}">{s}</a>'
    if b.get("username"):
        s += f' (@{b["username"]})'
    if b.get("contact"):
        s += f'\nКонтакт: {html.escape(b["contact"])}'
    if (b.get("tg_id") or 0) < 0:
        s += "\nЗапись по ссылке, без Telegram"
    return s


def card(b):
    s = f'{who(b)}\n{html.escape(b["title"])}\n{day_ru(b["date"])}, {hm(b["start"])}–{hm(b["end"])}'
    if b["price"]:
        s += "\n" + html.escape(b["price"])
    if b.get("comment"):
        s += f'\nКомментарий: {html.escape(b["comment"])}'
    return s


# ---------------------------------------------------------------- Telegram

class Telegram:
    def __init__(self, st, env):
        self.st, self.base = st, env["BASE_URL"].rstrip("/")
        self.token, self.session = env["BOT_TOKEN"], None
        self.wake = asyncio.Event()
        self.username = ""
        self.api = self.gcal = None

    def is_owner(self, uid):
        """Хозяин или его запасной аккаунт."""
        return uid in (self.owner, (self.st.get("spare") or {}).get("id"))

    async def send_file(self, chat, name, data, caption):
        import aiohttp
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat))
        form.add_field("caption", caption)
        form.add_field("document", data, filename=name, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        async with self.session.post(f"{TG_API}/bot{self.token}/sendDocument", data=form,
                                     timeout=aiohttp.ClientTimeout(total=60)) as r:
            return (await r.json()).get("ok", False)

    async def send_base(self, chats, caption):
        """База клиентов файлом Excel. Возвращает, получил ли её хоть кто-то."""
        now = self.st.now()
        people = self.api.a_clients(None, {})["clients"]
        data = export.clients_file(people, hm, (now.date().isoformat(), now.hour * 60 + now.minute))
        good = False
        for chat in chats:
            good = await self.send_file(chat, f"клиенты-{now.date().isoformat()}.xlsx", data, caption) or good
        return good

    async def weekly(self):
        """Копия базы по понедельникам после 10:00 на основной и запасной аккаунт."""
        now = self.st.now()
        monday = (now.date() - timedelta(days=now.weekday())).isoformat()
        if not self.owner or self.st.get("base_sent") == monday or (now.weekday() == 0 and now.hour < 10):
            return
        if not self.st.one("SELECT 1 FROM bookings"):
            return
        chats = [x for x in (self.owner, (self.st.get("spare") or {}).get("id")) if x]
        if await self.send_base(chats, "Копия базы клиентов за неделю. Сохраните файл в надёжном месте."):
            self.st.set("base_sent", monday)

    async def call(self, method, _timeout=30, **p):
        import aiohttp
        async with self.session.post(f"{TG_API}/bot{self.token}/{method}", json=p,
                                     timeout=aiohttp.ClientTimeout(total=_timeout)) as r:
            return await r.json()

    def about(self):
        """Текст в пустом чате, который человек видит до кнопки «Старт». Telegram берёт не больше 512 знаков."""
        for code, lang in (("", "ru"), ("en", "en")):
            self.queue("setMyDescription", description=self.st.tr(self.st.cfg["text_hello"], lang)[:512], language_code=code)

    def queue(self, method, _mailing=None, **p):
        self.st.run("INSERT INTO outbox(method,payload,mailing) VALUES(?,?,?)", method, json.dumps(p, ensure_ascii=False), _mailing)
        self.wake.set()

    def send(self, chat, text, buttons=None, mailing=None):
        if not chat:
            return
        if chat < 0:
            return self.relay(chat, text)
        p = {"chat_id": chat, "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        if buttons:
            p["reply_markup"] = {"inline_keyboard": buttons}
        self.queue("sendMessage", mailing, **p)

    # -------- клиенты без Telegram: у них отрицательный номер, пишет им сам Вадим в WhatsApp

    def for_whatsapp(self, guest, text):
        """Текст для WhatsApp: без разметки и с личной ссылкой клиента. Возвращает текст и адрес кнопки."""
        g = self.st.one("SELECT * FROM guests WHERE tg_id=?", guest) or {"token": "", "phone": ""}
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        if g["token"]:
            plain += f'\n\n{self.st.tr("Мои записи", self.st.lang(guest))}: {self.base}/#k={g["token"]}'
        url = "https://wa.me/" + g["phone"].lstrip("+")
        full = url + "?text=" + quote(plain)
        return plain, full if len(full) <= WA_LIMIT else url

    def relay(self, guest, text):
        """Сообщение клиенту без Telegram: Вадим получает готовый текст и кнопку, которая откроет WhatsApp."""
        b = self.st.one("SELECT name,contact FROM bookings WHERE tg_id=? ORDER BY id DESC", guest) or {"name": "", "contact": ""}
        plain, url = self.for_whatsapp(guest, text)
        note = "" if "?text=" in url else "\n\nТекст длинный: скопируйте его отсюда и вставьте в WhatsApp."
        self.send(self.owner, f'<b>Отправьте клиенту в WhatsApp</b>\n{html.escape(b["name"])}, {html.escape(b["contact"])}\n\n'
                  f'<blockquote>{html.escape(plain)}</blockquote>{note}', [[{"text": "Открыть WhatsApp", "url": url}]])

    def booked_text(self, b, prep):
        """Подтверждение и подготовка волос, готовые части текста для клиента."""
        lang, cfg = self.st.lang(b["tg_id"]), self.st.cfg
        tpl = cfg["text_prep_" + prep] if prep in PREPS else ""
        return [html.escape(fill(self.st, x, b, lang)) for x in (cfg["text_booked"], tpl) if x.strip()]

    def web(self, text, path):
        return {"text": text, "web_app": {"url": self.base + path}}

    @property
    def owner(self):
        return self.st.get("owner")

    def write_button(self, b):
        """Кнопка «Написать»: только если ссылка точно откроется."""
        if (b.get("tg_id") or 0) < 0:
            return [{"text": "Написать в WhatsApp", "url": "https://wa.me/" + re.sub(r"\D", "", b["contact"])}]
        return [{"text": "Написать клиенту", "url": f'https://t.me/{b["username"]}'}] if b.get("username") else []

    def tell_owner(self, head, b, extra="", button=None):
        self.send(self.owner, f"<b>{head}</b>\n\n{card(b)}{extra}",
                  [r for r in [button or self.write_button(b), [self.web("Открыть день", f'/admin?day={b["date"]}')]] if r])

    def my_buttons(self, lang):
        rows = [[self.web(self.st.tr("Мои записи", lang), "/?screen=my")]]
        return rows + self.address_button(lang)

    def address_button(self, lang):
        cfg = self.st.cfg
        return [[{"text": self.st.tr("Адрес салона", lang), "callback_data": "addr"}]] if cfg["address"] or cfg["map_url"] else []

    def send_address(self, chat, lang):
        """Адрес отдельным сообщением: фото входа, как пройти и кнопка с картой."""
        cfg, t = self.st.cfg, lambda s: self.st.tr(s, lang)
        body = "\n\n".join(html.escape(x) for x in (t(cfg["address"]), t(cfg["way"])) if x)
        body = f'<b>{t("Адрес салона")}</b>\n\n{body}'.strip()
        buttons = [[{"text": "Google Maps", "url": cfg["map_url"]}]] if cfg["map_url"] else None
        if not cfg["address_photo"]:
            return self.send(chat, body, buttons)
        p = {"chat_id": chat, "photo": f'{self.base}/{cfg["address_photo"]}', "caption": body, "parse_mode": "HTML"}
        if buttons:
            p["reply_markup"] = {"inline_keyboard": buttons}
        self.queue("sendPhoto", **p)

    def booked(self, b, prep):
        """Подтверждение клиенту и, если услуга требует, отдельным сообщением подготовка волос."""
        parts = self.booked_text(b, prep)
        if b["tg_id"] < 0:
            return self.send(b["tg_id"], "\n\n".join(parts))
        self.send(b["tg_id"], parts[0], self.my_buttons(self.st.lang(b["tg_id"])))
        for x in parts[1:]:
            self.send(b["tg_id"], x)

    async def outbox_loop(self):
        while True:
            self.wake.clear()
            for m in self.st.rows("SELECT * FROM outbox WHERE next_at<=? ORDER BY mailing IS NOT NULL,id LIMIT 20", time.time()):
                wait, done = None, False
                try:
                    r = await self.call(m["method"], **json.loads(m["payload"]))
                    done = bool(r.get("ok"))
                    if not done:
                        code = r.get("error_code", 0)
                        if code == 429 or code >= 500:
                            wait = r.get("parameters", {}).get("retry_after", 5)
                        else:   # клиент заблокировал бота и т.п.: повторять бессмысленно
                            log.warning("не отправлено %s: %s", m["method"], r.get("description"))
                            if m["method"] == "sendPhoto" and code == 400:   # фото не загрузилось: адрес всё равно отправим
                                p = json.loads(m["payload"])
                                self.send(p["chat_id"], p["caption"], p.get("reply_markup", {}).get("inline_keyboard"))
                except Exception as e:
                    wait = min(300, 5 * 2 ** m["tries"])
                    log.warning("нет связи с Telegram: %s", type(e).__name__)
                if wait is None or m["tries"] > 100:
                    self.st.run("DELETE FROM outbox WHERE id=?", m["id"])
                    if m["mailing"]:
                        k = "sent" if done else "failed"
                        self.st.run(f"UPDATE mailings SET {k}={k}+1 WHERE id=?", m["mailing"])
                else:
                    self.st.run("UPDATE outbox SET tries=tries+1,next_at=? WHERE id=?", time.time() + wait, m["id"])
                await asyncio.sleep(0.05)
            try:
                await asyncio.wait_for(self.wake.wait(), 5)
            except asyncio.TimeoutError:
                pass

    async def poll_loop(self):
        offset = 0
        while True:
            try:
                if not self.username:
                    me = await self.call("getMe")
                    self.username = me["result"]["username"]
                    await self.call("deleteWebhook")
                    await self.call("setMyCommands", commands=[{"command": "start", "description": "Записаться"}])
                    await self.call("setMyCommands", commands=[{"command": "start", "description": "Book"}], language_code="en")
                    await self.call("setChatMenuButton", menu_button={"type": "web_app", **self.web("Запись", "/")})
                    self.about()
                    self.owner_menu()
                r = await self.call("getUpdates", _timeout=65, offset=offset, timeout=50,
                                    allowed_updates=["message", "callback_query"])
                if not r.get("ok"):
                    log.warning("getUpdates: %s", r.get("description"))
                    await asyncio.sleep(5)
                    continue
                for u in r["result"]:
                    offset = u["update_id"] + 1
                    try:
                        self.handle(u)
                    except Exception:
                        log.exception("ошибка в сообщении")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("нет связи с Telegram: %s", type(e).__name__)
                await asyncio.sleep(5)

    def owner_menu(self):
        if self.owner:
            for uid in filter(None, (self.owner, (self.st.get("spare") or {}).get("id"))):
                self.queue("setChatMenuButton", chat_id=uid, menu_button={"type": "web_app", **self.web("Кабинет", "/admin")})

    def client_menu(self, uid, lang):
        """Кнопка слева от строки ввода на языке клиента. У хозяина там «Кабинет»."""
        if uid > 0 and not self.is_owner(uid):
            self.queue("setChatMenuButton", chat_id=uid,
                       menu_button={"type": "web_app", **self.web(self.st.tr("Запись", lang), "/")})

    def handle(self, u):
        if cb := u.get("callback_query"):
            return self.callback(cb)
        m = u.get("message")
        if not m or m["chat"]["type"] != "private":
            return
        uid, text = m["from"]["id"], m.get("text", "")
        if text.startswith("/start own_"):
            return self.claim(m["from"], text[len("/start own_"):])
        if text.startswith("/start spare_"):
            return self.claim_spare(m["from"], text[len("/start spare_"):])
        cfg = self.st.cfg
        if self.is_owner(uid):
            return self.send(uid, "Ваш кабинет: календарь, записи, услуги, цены и тексты.",
                             [[self.web("Открыть кабинет", "/admin")], [self.web("Как видит клиент", "/")]])
        lang = self.st.meet(m["from"])
        t = lambda s: self.st.tr(s, lang)
        mine = self.st.one("SELECT 1 FROM bookings WHERE tg_id=? AND status='active' AND date>=?", uid, self.st.now().date().isoformat())
        book = [[self.web(t("Записаться"), "/")], *([[self.web(t("Мои записи"), "/?screen=my")]] if mine else []), *self.address_button(lang)]
        direct = [[{"text": t("Связаться с Вадимом"), "url": f'https://t.me/{cfg["contact"]}'}]] if cfg["contact"] else []
        if text.startswith("/start"):
            self.client_menu(uid, lang)
            return self.send(uid, html.escape(t(cfg["text_hello"])), book + direct)
        note = t("Этот чат ведёт бот, поэтому сообщения здесь я не читаю. Записаться можно по кнопке.")
        book += direct
        self.send(uid, note, book)

    def claim(self, user, code):
        good = self.st.get("owner_code")
        if not good or not hmac.compare_digest(good.encode(), code.encode()):
            return self.send(user["id"], "Эта ссылка уже использована или неверна.")
        old = self.owner
        self.st.set("owner_code", None)
        self.st.set("owner", user["id"])
        if (self.st.get("spare") or {}).get("id") == user["id"]:
            self.st.set("spare", None)
        cfg = self.st.cfg
        if user.get("username"):
            cfg["contact"] = user["username"]
            self.st.set("settings", cfg)
        if old and old != user["id"]:
            self.queue("setChatMenuButton", chat_id=old, menu_button={"type": "web_app", **self.web("Запись", "/")})
        self.owner_menu()
        self.send(user["id"], "Готово, вы хозяин этого бота. Новые записи будут приходить сюда.\n\n"
                  "Начните с кабинета: откройте рабочие дни в календаре, впишите цены и адрес. "
                  "Пока ни один день не открыт, клиенты записаться не могут.",
                  [[self.web("Открыть кабинет", "/admin")], [self.web("Как видит клиент", "/")]])

    def claim_spare(self, user, code):
        good = self.st.get("spare_code") or ["", 0]
        if not good[0] or not hmac.compare_digest(good[0].encode(), code.encode()) or time.time() > good[1]:
            return self.send(user["id"], "Эта ссылка уже использована или устарела. Создайте новую в кабинете.")
        if user["id"] == self.owner:
            return self.send(user["id"], "Это ваш основной аккаунт. Откройте эту ссылку в другом, запасном.")
        self.st.set("spare_code", None)
        name = " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()[:60]
        name += f' (@{user["username"]})' if user.get("username") else ""
        old = (self.st.get("spare") or {}).get("id")
        self.st.set("spare", {"id": user["id"], "name": name})
        if old and old != user["id"]:
            self.queue("setChatMenuButton", chat_id=old, menu_button={"type": "web_app", **self.web("Запись", "/")})
        self.owner_menu()
        self.send(user["id"], "Готово, это запасной вход в ваш кабинет. Уведомления о записях приходят на основной аккаунт. "
                  "Если потеряете его, откройте здесь кабинет: «Настройки» → «Доступ и копия базы» → «Сделать этот аккаунт основным».",
                  [[self.web("Открыть кабинет", "/admin")]])
        self.send(self.owner, f"Запасной аккаунт подключён: {html.escape(name)}. Если это не вы, сразу уберите его: "
                  "«Настройки» → «Доступ и копия базы».", [[self.web("Открыть кабинет", "/admin")]])

    def callback(self, cb):
        answer = "Эта кнопка больше не работает"
        kind, _, bid = cb.get("data", "").partition(":")
        if kind in ("gmove", "gback", "gdel") and bid.isdigit() and self.is_owner(cb["from"]["id"]) and self.gcal:
            try:
                answer = self.gcal.answer(self.api, kind, int(bid))
            except Oops as e:
                answer = str(e)[:190]
        if kind == "mute":
            self.st.run("INSERT OR IGNORE INTO muted VALUES(?,?)", cb["from"]["id"], self.st.now().isoformat(timespec="seconds"))
            answer = "Больше не пришлю новостей. Напоминания о записи останутся."
        if kind == "addr" and self.address_button("ru"):
            answer = ""
            self.send_address(cb["from"]["id"], self.st.lang(cb["from"]["id"]))
        if kind == "ok" and bid.isdigit():
            b = self.st.one("SELECT * FROM bookings WHERE id=? AND tg_id=? AND status='active'",
                            int(bid), cb["from"]["id"])
            if b:
                answer = "Спасибо, жду вас!"
                if not b["confirmed"]:
                    self.st.run("UPDATE bookings SET confirmed=1 WHERE id=?", b["id"])
                    self.send(self.owner, f'✓ {html.escape(b["name"])} подтверждает запись: '
                              f'{day_ru(b["date"])}, {hm(b["start"])}')
        self.queue("answerCallbackQuery", callback_query_id=cb["id"],
                   text=self.st.tr(answer, self.st.lang(cb["from"]["id"])))

    # -------- напоминания

    def tick(self):
        st = self.st
        now = st.now()
        if now.hour * 60 + now.minute < st.cfg["remind_at"]:
            return
        tomorrow = (now.date() + timedelta(days=1)).isoformat()
        for b in st.rows("SELECT * FROM bookings WHERE date=? AND status='active' AND reminded=0 AND tg_id<>0", tomorrow):
            st.run("UPDATE bookings SET reminded=1 WHERE id=?", b["id"])
            lang = st.lang(b["tg_id"])
            self.send(b["tg_id"], html.escape(fill(st, st.cfg["text_remind"], b, lang)),
                      [[{"text": st.tr("Всё в силе", lang), "callback_data": f'ok:{b["id"]}'}]] + self.my_buttons(lang))
        if st.get("digest") != tomorrow and self.owner:
            st.set("digest", tomorrow)
            rows = st.rows("SELECT * FROM bookings WHERE date=? AND status='active' ORDER BY start", tomorrow)
            if rows:
                lines = [f'{hm(b["start"])}–{hm(b["end"])}  {html.escape(b["name"])}, {html.escape(b["title"])}'
                         + ("" if b["tg_id"] else "\n   ⚠️ записан вручную, напомните сами") for b in rows]
                self.send(self.owner, f"<b>Завтра, {day_ru(tomorrow)}</b>\n\n" + "\n".join(lines),
                          [[self.web("Открыть день", f"/admin?day={tomorrow}")]])

    async def tick_loop(self):
        while True:
            try:
                self.tick()
                self.backup()
                await self.weekly()
            except Exception:
                log.exception("ошибка в напоминаниях")
            await asyncio.sleep(20)

    def backup(self):
        name = DATA / "backups" / f"{date.today().isoformat()}.db"
        if name.exists():
            return
        name.parent.mkdir(exist_ok=True)
        with sqlite3.connect(name) as copy:
            self.st.db.backup(copy)
        self.st.run("DELETE FROM visits WHERE date<?", (date.today() - timedelta(days=VISITS_KEEP)).isoformat())
        for old in sorted(name.parent.glob("*.db"))[:-14]:
            old.unlink()


# ---------------------------------------------------------------- проверка, кто открыл приложение

def check_init(init, token, max_age=172800):
    try:
        data = dict(parse_qsl(init, strict_parsing=True))
        got = data.pop("hash")
        msg = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        good = hmac.new(key, msg.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(good.encode(), got.encode()):
            return None
        if time.time() - int(data["auth_date"]) > max_age:
            return None
        return json.loads(data["user"])
    except (ValueError, KeyError):
        return None


def check_guest(header):
    """Клиент без Telegram: браузер сам придумал длинный секретный код, номер клиента считаем из него."""
    m = re.fullmatch(r"web ([\w-]{43}) ([\w-]{2,12})", header, re.A)
    if not m:
        return None
    return {"id": -1 - int(hashlib.sha256(m[1].encode()).hexdigest()[:13], 16), "web": m[1], "language_code": m[2]}


def phone(v):
    """Номер WhatsApp с кодом страны: +15551234567."""
    v = re.sub(r"\(0\)", "", text(v, 40))
    v = "+" + v[2:] if v.startswith("00") else v
    d = re.sub(r"\D", "", v)
    if not v.startswith("+") or not 8 <= len(d) <= 15 or d.startswith("0"):
        raise Oops("Напишите номер WhatsApp с кодом страны, например +1 555 123 4567.")
    return "+" + re.sub(r"^840", "84", d)


def text(v, limit, need=None):
    v = str(v or "").strip()[:limit]
    if need and not v:
        raise Oops(need)
    return v


def minutes(v, lo=0, hi=1440):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise Oops("Неверное время.")
    return v


def link(v, what):
    v = text(v, 500)
    if v and not re.match(r"https?://\S+$", v):
        raise Oops(f"{what}: ссылка должна начинаться с https://")
    return v


def photo_ref(v):
    v = str(v or "")
    if v and not re.fullmatch(r"(img|photos)/[\w-]+\.jpg", v):
        raise Oops("Неверное фото.")
    return v


# ---------------------------------------------------------------- действия клиента

class Api:
    def __init__(self, st, tg):
        self.st, self.tg = st, tg
        self.web_used = []      # (когда, из какой сети) записывались без Telegram за сутки

    def web_guard(self, user, contact):
        """Защита от ложных записей по открытой ссылке. В Telegram за это отвечает сам аккаунт."""
        if not user.get("web"):
            return
        self.web_used = [x for x in self.web_used if time.time() - x[0] < 86400]
        n = self.st.one("SELECT COUNT(*) n FROM bookings WHERE tg_id<0 AND contact=? AND status='active' AND date>=?",
                        contact, self.st.now().date().isoformat())["n"]
        if n >= MAX_ACTIVE or len(self.web_used) >= WEB_PER_DAY or sum(x[1] == user["ip"] for x in self.web_used) >= WEB_PER_IP:
            raise Oops("Слишком много записей подряд. Напишите мне лично, и мы договоримся.")

    def web_done(self, user, contact):
        if user.get("web"):
            self.web_used.append((time.time(), user["ip"]))
            self.st.run("INSERT INTO guests VALUES(?,?,?) ON CONFLICT(tg_id) DO UPDATE SET phone=excluded.phone",
                        user["id"], user["web"], contact)

    def booking_view(self, b):
        b = for_client(b, self.st.lang(b["tg_id"]))
        return {k: b[k] for k in ("id", "date", "start", "end", "title", "price", "variant")} | {
            "can_change": client_can_change(self.st, b)}

    def boot(self, user, p):
        st, cfg, lang = self.st, self.st.cfg, self.st.meet(user)
        if not self.tg.is_owner(user["id"]):
            st.seen(user, SEEN_OPEN)
        today = st.now().date().isoformat()
        mine = st.rows("SELECT * FROM bookings WHERE tg_id=? AND status='active' AND date>=? ORDER BY date,start",
                       user["id"], today)
        last = st.one("SELECT name,contact FROM bookings WHERE tg_id=? ORDER BY id DESC", user["id"]) or {}
        return {
            "lang": lang, "en": st.english,
            "settings": {k: cfg[k] for k in ("title_back", "title", "name", "tagline", "address", "way", "address_photo", "map_url", "instagram", "contact", "whatsapp",
                                             "currency", "text_other", "remind_at", "ask_phone", "home_photo",
                                             "len_note")},
            "sections": st.get("sections"), "works": st.get("works"),
            "services": [s for s in with_sums(st.get("services")) if s["active"]],
            "me": {"name": last.get("name") or "",   # имя клиент пишет сам: в Telegram оно часто не настоящее
                    "contact": last.get("contact") or "",
                   "username": user.get("username", ""), "owner": self.tg.is_owner(user["id"])},
            "bookings": [self.booking_view(b) for b in mine], "today": today,
        }

    def lang(self, user, p):
        lang = p.get("lang")
        if lang not in ("ru", "en"):
            raise Oops("Неверный запрос.")
        self.st.run("INSERT INTO langs VALUES(?,?) ON CONFLICT(tg_id) DO UPDATE SET lang=excluded.lang", user["id"], lang)
        self.tg.client_menu(user["id"], lang)
        return self.boot(user, {})

    def seen(self, user, p):
        step, service = p.get("step"), p.get("service")
        if isinstance(step, bool) or not isinstance(step, int) or not SEEN_OPEN <= step <= SEEN_LAST:
            raise Oops("Неверный запрос.")
        if service not in [s["id"] for s in self.st.get("services")]:
            service = None
        if not self.tg.is_owner(user["id"]):
            self.st.seen(user, step, service)
        return {}

    def tap(self, user, p):
        if p.get("what") not in ("insta", "back", "write"):
            raise Oops("Неверный запрос.")
        if not self.tg.is_owner(user["id"]):
            self.st.tapped(user, p["what"])
        return {}

    def speaks(self, uid):
        """Пометка для Вадима: на каком языке отвечать клиенту."""
        return "\n\nЯзык клиента: английский" if self.st.lang(uid) == "en" else ""

    def slots(self, user, p):
        st, skip = self.st, None
        if p.get("booking"):
            b = self.own(user, p["booking"])
            v, skip = self.variant_of(b), b["id"]
        else:
            v = st.variant(p.get("variant"), length=p.get("length"), extras=p.get("extras"))
        today = st.now().date()
        days = []
        for r in st.rows("SELECT date FROM days WHERE date>=? AND date<=? ORDER BY date", today.isoformat(),
                         (today + timedelta(days=st.cfg["horizon_days"])).isoformat()):
            day, found = day_offers(st, r["date"], v, skip)
            if found:
                days.append({"date": r["date"], "started": bool(day["bookings"]), "slots": found})
        return {"days": days, "dur": v["dur"]}

    def variant_of(self, b):
        """Услуга существующей записи: длительность и вид берём из самой записи."""
        return {"dur": b["end"] - b["start"], "kind": b["kind"], "complex": bool(b["complex"])}

    def own(self, user, bid):
        b = self.st.one("SELECT * FROM bookings WHERE id=? AND tg_id=? AND status='active'", bid, user["id"])
        if not b:
            raise Oops("Запись не найдена.")
        return b

    def check_slot(self, d, start, v, skip=None):
        _, found = day_offers(self.st, d, v, skip)
        if start not in [s for s, _ in found]:
            raise Oops("Это время только что заняли. Выберите другое, пожалуйста.")

    def person(self, user, p):
        if user.get("web"):
            name = text(p.get("name"), 60, "Напишите, как вас зовут.")
            return name, phone(p.get("contact"))
        contact = text(p.get("contact"), 100)
        if not user.get("username") and not contact:
            raise Oops("Оставьте телефон: у вас в Telegram нет имени пользователя, и иначе с вами не связаться.")
        return text(p.get("name"), 60, "Напишите, как вас зовут."), contact

    def book(self, user, p):
        st = self.st
        v = st.variant(p.get("variant"), length=p.get("length"), need_length=True, extras=p.get("extras"))
        d, start = norm_date(p.get("date")), minutes(p.get("start"))
        name, contact = self.person(user, p)
        today = st.now().date().isoformat()
        n = st.one("SELECT COUNT(*) n FROM bookings WHERE tg_id=? AND status='active' AND date>=?", user["id"], today)["n"]
        if n >= MAX_ACTIVE and not self.tg.is_owner(user["id"]):
            raise Oops("У вас уже несколько записей. Чтобы добавить ещё одну, напишите мне лично.")
        self.web_guard(user, contact)
        self.check_slot(d, start, v)
        bid = st.run(
            "INSERT INTO bookings(date,start,end,title,price,kind,complex,variant,tg_id,username,name,contact,comment,"
            "reminded,created,title_en,due) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            d, start, start + v["dur"], v["title"], v["price_text"], v["kind"], int(v["complex"]), v["id"],
            user["id"], user.get("username", ""), name, contact, text(p.get("comment"), 500),
            remind_state(st, d), st.now().isoformat(timespec="seconds"), v["title_en"], v["due"])
        b = st.one("SELECT * FROM bookings WHERE id=?", bid)
        if user.get("web"):     # подтверждение клиент видит на экране, а Вадим может отправить его одной кнопкой
            self.web_done(user, contact)
            parts = self.tg.booked_text(b, v["prep"])
            url = self.tg.for_whatsapp(b["tg_id"], "\n\n".join(parts))[1]
            if "?text=" not in url:
                url = self.tg.for_whatsapp(b["tg_id"], parts[0])[1]
            self.tg.tell_owner("Новая запись", b, self.speaks(user["id"]), [{"text": "Подтвердить в WhatsApp", "url": url}])
            return {**self.booking_view(b), "prep": html.unescape(parts[1]) if len(parts) > 1 else ""}
        self.tg.booked(b, v["prep"])
        self.tg.tell_owner("Новая запись", b, self.speaks(user["id"]))
        return self.booking_view(b)

    def move(self, user, p):
        st, b = self.st, self.own(user, p.get("id"))
        if not client_can_change(st, b):
            raise Oops("В день записи перенести её здесь нельзя. Напишите мне лично.")
        d, start = norm_date(p.get("date")), minutes(p.get("start"))
        self.check_slot(d, start, self.variant_of(b), b["id"])
        return self.booking_view(self.do_move(b, d, start, b["end"] - b["start"], by_owner=False))

    def do_move(self, b, d, start, dur, by_owner):
        st = self.st
        st.run("UPDATE bookings SET date=?,start=?,end=?,reminded=?,confirmed=0 WHERE id=?",
               d, start, start + dur, remind_state(st, d), b["id"])
        new = st.one("SELECT * FROM bookings WHERE id=?", b["id"])
        was = f'{day_ru(b["date"])}, {hm(b["start"])}'
        if b["tg_id"] > 0 or b["tg_id"] and by_owner:     # без Telegram клиент сам видит новое время на экране
            lang = st.lang(b["tg_id"])
            t = lambda s: st.tr(s, lang)
            self.tg.send(b["tg_id"], f'{t("Запись перенесена.")}\n\n{html.escape(for_client(b, lang)["title"])}\n'
                         f'{t("Было")}: {day_ru(b["date"], lang)}, {hm(b["start"])}\n'
                         f'{t("Стало")}: {day_ru(d, lang)}, {hm(start)}–{hm(start + dur)}', self.tg.my_buttons(lang))
        if not by_owner:
            self.tg.tell_owner("Клиент перенёс запись", new, f"\n\nБыло: {was}")
        return new

    def cancel(self, user, p):
        b = self.own(user, p.get("id"))
        if not client_can_change(self.st, b):
            raise Oops("В день записи отменить её здесь нельзя. Напишите мне лично.")
        self.st.run("UPDATE bookings SET status='cancelled' WHERE id=?", b["id"])
        self.tg.tell_owner("Клиент отменил запись", b)
        if b["tg_id"] > 0:
            self.tell_cancelled(b, "Запись отменена", "Записаться снова")
        return {}

    def tell_cancelled(self, b, head, button, note=""):
        lang = self.st.lang(b["tg_id"])
        self.tg.send(b["tg_id"], f'{self.st.tr(head, lang)}: {html.escape(for_client(b, lang)["title"])}, '
                     f'{day_ru(b["date"], lang)}, {hm(b["start"])}.' + (f"\n\n{html.escape(note)}" if note else ""),
                     [[self.tg.web(self.st.tr(button, lang), "/")]])

    def request(self, user, p):
        st = self.st
        v = st.variant(p.get("variant"), length=p.get("length"), need_length=True, extras=p.get("extras"))
        name, contact = self.person(user, p)
        n = st.one("SELECT COUNT(*) n FROM requests WHERE tg_id=? AND status='new'", user["id"])["n"]
        if n >= MAX_REQUESTS:
            raise Oops("Я уже получил ваши просьбы и скоро отвечу.")
        wish = text(p.get("text"), 500, "Напишите, когда вам удобно.")
        self.web_guard(user, contact)
        rid = st.run("INSERT INTO requests(tg_id,username,name,contact,variant,title,text,created,length,extras)"
                     " VALUES(?,?,?,?,?,?,?,?,?,?)",
                     user["id"], user.get("username", ""), name, contact, v["id"], v["title"], wish,
                     st.now().isoformat(timespec="seconds"), p.get("length") if v["by_length"] else None,
                     ",".join(p.get("extras") or []))
        self.web_done(user, contact)
        r = st.one("SELECT * FROM requests WHERE id=?", rid)
        self.tg.send(self.tg.owner, f'<b>Просит другое время</b>\n\n{who(r)}\n{html.escape(r["title"])}\n\n'
                     f'«{html.escape(wish)}»{self.speaks(user["id"])}',
                     [x for x in [self.tg.write_button(r), [self.tg.web("Записать клиента", f"/admin?request={rid}")]] if x])
        return {}

    # ------------------------------------------------------------ кабинет

    def a_state(self, user, p):
        st = self.st
        today = st.now().date()
        lo = (today - timedelta(days=31)).isoformat()
        return {
            "today": today.isoformat(), "now": st.now().hour * 60 + st.now().minute, "en": st.english, "settings": st.cfg, "sections": st.get("sections"),
            "services": st.get("services"),
            "shown": {v["id"]: v for s in with_sums(st.get("services")) for v in s["variants"]}, "works": st.get("works"),
            "days": st.rows("SELECT * FROM days WHERE date>=? ORDER BY date", lo),
            "blocks": st.rows("SELECT * FROM blocks WHERE date>=? ORDER BY start", lo),
            "bookings": st.rows("SELECT * FROM bookings WHERE date>=? AND status='active' ORDER BY date,start", lo),
            "requests": st.rows("SELECT * FROM requests WHERE status='new' ORDER BY id"),
            "base": self.tg.base, "bot": self.tg.username, "gcal": self.tg.gcal.status() if self.tg.gcal else {"on": False}, "google": self.google(lo),
            "spare": (st.get("spare") or {}).get("name", ""), "is_spare": user["id"] != self.tg.owner,
        }

    def google(self, since):
        """События Google для календаря в кабинете: свои с названием, чужие только как «нет свободного кресла»."""
        out = []
        for r in self.st.rows("SELECT DISTINCT date FROM gevents WHERE date>=? ORDER BY date", since):
            closed, own, full = gcal.google_day(self.st, r["date"])
            out += [{"date": r["date"], "start": x["start"], "end": x["end"], "text": x["title"] or "Без названия"} for x in own]
            out += [{"date": r["date"], "start": a, "end": b, "text": "", "full": True} for a, b in full]
            if closed:
                out.append({"date": r["date"], "all": True})
        return out

    def a_gcal_code(self, user, p):
        return {"code": self.tg.gcal.code(text(p.get("name"), 80, "Напишите название календаря."))}

    async def a_gcal_on(self, user, p):
        try:
            await self.tg.gcal.connect(text(p.get("url"), 400))
        except gcal.Trouble as e:
            raise Oops(str(e))
        return self.a_state(user, {})

    async def a_gcal_check(self, user, p):
        try:
            await self.tg.gcal.sync()
        except gcal.Trouble as e:
            raise Oops(str(e))
        return self.a_state(user, {})

    def a_gcal_off(self, user, p):
        self.tg.gcal.disconnect()

    def a_spare(self, user, p):
        """Запасной аккаунт: ссылка, отключение, «сделать основным»."""
        st, tg, do = self.st, self.tg, p.get("do")
        spare = st.get("spare") or {}
        if do == "link":
            code = secrets.token_urlsafe(16)
            st.set("spare_code", [code, time.time() + 3600])
            return {"link": f"https://t.me/{tg.username}?start=spare_{code}"}
        if do == "remove" and user["id"] == tg.owner:
            st.set("spare", None)
            if spare:
                tg.queue("setChatMenuButton", chat_id=spare["id"], menu_button={"type": "web_app", **tg.web("Запись", "/")})
        elif do == "main" and user["id"] == spare.get("id"):
            old, cfg = tg.owner, st.cfg
            st.set("owner", user["id"])
            st.set("spare", None)
            if user.get("username"):
                cfg["contact"] = user["username"]
                st.set("settings", cfg)
            if old:
                tg.queue("setChatMenuButton", chat_id=old, menu_button={"type": "web_app", **tg.web("Запись", "/")})
                tg.send(old, "Кабинет переведён на ваш запасной аккаунт. Этот аккаунт больше не открывает кабинет.")
            tg.owner_menu()
            tg.send(user["id"], "Теперь это основной аккаунт: новые записи будут приходить сюда. Подключите новый запасной.")
        else:
            raise Oops("Неверный запрос.")

    async def a_export(self, user, p):
        try:
            good = await self.tg.send_base([user["id"]], "База клиентов. Файл открывается в Excel и Google Таблицах.")
        except Exception:
            log.exception("файл базы")
            good = False
        if not good:
            raise Oops("Не получилось отправить файл. Попробуйте ещё раз.")
        return {}

    def a_day(self, user, p):
        st, cfg = self.st, self.st.cfg
        d = norm_date(p.get("date"))
        if p.get("open"):
            st.run("INSERT OR IGNORE INTO days VALUES(?,?,?,?)", d, cfg["day_start"], cfg["day_end"], cfg["color_end"])
        else:
            st.run("DELETE FROM days WHERE date=?", d)

    def a_hours(self, user, p):
        s, e, c = self.hours(p)
        self.st.run("UPDATE days SET start=?,end=?,color_end=? WHERE date=?", s, e, c, norm_date(p.get("date")))

    def hours(self, p):
        s, e, c = minutes(p.get("start")), minutes(p.get("end")), minutes(p.get("color_end"))
        if not s < e <= c:
            raise Oops("Проверьте часы: конец дня должен быть позже начала, а окрашивание заканчиваться не раньше стрижек.")
        return s, e, c

    def a_block(self, user, p):
        s, e = minutes(p.get("start")), minutes(p.get("end"))
        if s >= e:
            raise Oops("Конец должен быть позже начала.")
        self.st.run("INSERT INTO blocks(date,start,end,note) VALUES(?,?,?,?)",
                    norm_date(p.get("date")), s, e, text(p.get("note"), 100))

    def a_unblock(self, user, p):
        self.st.run("DELETE FROM blocks WHERE id=?", p.get("id"))

    def no_overlap(self, d, start, dur, skip=None, google=True):
        if start + dur > 1440:
            raise Oops("Запись не помещается в этот день.")
        o = overlaps(self.st, d, start, start + dur, skip)
        if o:
            raise Oops(f'Пересекается с записью: {o["name"]}, {hm(o["start"])}–{hm(o["end"])}.')
        if not google:
            return
        _, own, full = gcal.google_day(self.st, d)
        for r in own:
            if r["start"] < start + dur and r["end"] > start and not (skip and self.st.one("SELECT 1 FROM bookings WHERE id=? AND gid=?", skip, r["gid"])):
                raise Oops(f'В Google Календаре у вас уже есть запись: {hm(r["start"])}–{hm(r["end"])}.')
        for a, b in full:
            if a < start + dur and b > start:
                raise Oops(f"{hm(a)}–{hm(b)} оба кресла заняты коллегами.")

    def a_book(self, user, p):
        st = self.st
        v = st.variant(p.get("variant"), only_active=False, length=p.get("length"), need_length=True,
                       extras=p.get("extras"))
        d, start, dur = norm_date(p.get("date")), minutes(p.get("start")), minutes(p.get("dur"), 5)
        self.no_overlap(d, start, dur)
        r = st.one("SELECT * FROM requests WHERE id=?", p["request"]) if p.get("request") else None
        bid = st.run(
            "INSERT INTO bookings(date,start,end,title,price,kind,complex,variant,tg_id,username,name,contact,comment,"
            "reminded,created,title_en,due) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            d, start, start + dur, v["title"], v["price_text"], v["kind"], int(v["complex"]), v["id"],
            r["tg_id"] if r else 0, r["username"] if r else text(p.get("username"), 40).lstrip("@"),
            text(p.get("name"), 60, "Напишите имя клиента."), text(p.get("contact"), 100), text(p.get("comment"), 500),
            remind_state(st, d), st.now().isoformat(timespec="seconds"), v["title_en"], v["due"])
        if r:
            st.run("UPDATE requests SET status='done' WHERE id=?", r["id"])
            b = st.one("SELECT * FROM bookings WHERE id=?", bid)
            self.tg.booked(b, v["prep"])

    def a_booking(self, p):
        b = self.st.one("SELECT * FROM bookings WHERE id=? AND status='active'", p.get("id"))
        if not b:
            raise Oops("Запись не найдена, возможно, клиент её отменил.")
        return b

    def a_move(self, user, p):
        b = self.a_booking(p)
        d, start, dur = norm_date(p.get("date")), minutes(p.get("start")), minutes(p.get("dur"), 5)
        self.no_overlap(d, start, dur, b["id"])
        if (d, start, dur) != (b["date"], b["start"], b["end"] - b["start"]):
            self.do_move(b, d, start, dur, by_owner=True)

    def a_cancel(self, user, p):
        b = self.a_booking(p)
        self.st.run("UPDATE bookings SET status='cancelled' WHERE id=?", b["id"])
        if b["tg_id"]:
            self.tell_cancelled(b, "К сожалению, запись отменена", "Выбрать другое время", text(p.get("note"), 500))

    def a_clients(self, user, p):
        """База клиентов (записи, сложенные по людям) и кто заходил за последние 90 дней."""
        st = self.st
        rows = st.rows("SELECT id,date,start,end,title,price,due,paid,status,tg_id,username,name,contact,created "
                       "FROM bookings ORDER BY date DESC,start DESC")
        digits = lambda b: re.sub(r"\D", "", b["contact"] or "")
        # Записанных вручную узнаём по нику или телефону, если этот же человек записывался и через бота.
        known = {}
        for b in sorted(rows, key=lambda b: b["tg_id"] < 0):      # один человек и в Telegram, и по ссылке: главный Telegram
            if b["tg_id"]:
                for k in ("@" + (b["username"] or "").lower(), digits(b)):
                    if len(k) > 4:
                        known.setdefault(k, b["tg_id"])
        people = {}
        for b in rows:
            nick, phone = "@" + (b["username"] or "").lower(), digits(b)
            key = max(b["tg_id"], 0) or known.get(nick) or known.get(phone) or (nick if len(nick) > 1 else "") \
                or (phone if len(phone) > 6 else "") or "имя " + (b["name"] or "").strip().lower()
            c = people.setdefault(key, {"name": b["name"], "username": "", "contact": "", "tg_id": 0, "bookings": []})
            for k in ("username", "contact"):
                c[k] = c[k] or b[k] or c[k]
            c["tg_id"] = b["tg_id"] if b["tg_id"] > 0 else c["tg_id"] or b["tg_id"]
            c["bookings"].append({k: b[k] for k in ("id", "date", "start", "end", "title", "price", "due", "paid", "status", "created")})
        names = {s["id"]: s["name"] for s in st.get("services")}
        since = (st.now().date() - timedelta(days=90)).isoformat()
        visits = st.rows("SELECT * FROM visits WHERE date>=? ORDER BY date DESC", since)
        for v in visits:
            v["services"] = [names[x] for x in v["services"].split(",") if x in names]
        muted = {r["tg_id"] for r in st.rows("SELECT tg_id FROM muted")}
        langs = {r["tg_id"]: r["lang"] for r in st.rows("SELECT * FROM langs")}
        for c in people.values():
            c["muted"], c["lang"] = c["tg_id"] in muted, langs.get(c["tg_id"]) or "ru"
        return {"clients": list(people.values()), "visits": visits,
                "mailings": st.rows("SELECT id,created,text,total,sent,failed FROM mailings ORDER BY id DESC LIMIT 30")}

    def a_mail(self, user, p):
        """Рассылка выбранным клиентам. Бот может писать только тем, кто сам записывался через него."""
        st, owner = self.st, self.tg.owner
        ru, en = text(p.get("text"), 3000, "Напишите текст сообщения."), text(p.get("text_en"), 3000)

        def one(uid, name, lang, mailing=None):
            body = (en or ru) if lang == "en" else ru
            rows = [[self.tg.web(st.tr("Записаться", lang), "/")]] if p.get("button") else []
            rows.append([{"text": st.tr("Не присылать новости", lang), "callback_data": "mute"}])
            self.tg.send(uid, html.escape(body.replace("{имя}", name)), rows, mailing)

        if p.get("test"):
            one(owner, st.cfg["name"], "ru")
            if en:
                one(owner, st.cfg["name"], "en")
            return {}
        can = {c["tg_id"]: c for c in self.a_clients(user, {})["clients"] if c["tg_id"] > 0 and c["tg_id"] != owner and not c["muted"]}
        to = sorted({x for x in p.get("to") or [] if x in can})
        if not to:
            raise Oops("Выберите, кому отправить.")
        last = st.one("SELECT * FROM mailings ORDER BY id DESC")
        if last and last["text"] == ru and last["people"] == json.dumps(to) \
                and st.now() - datetime.fromisoformat(last["created"]) < timedelta(minutes=10):
            raise Oops("Это сообщение вы только что отправили этим же клиентам.")
        mid = st.run("INSERT INTO mailings(created,text,total,people) VALUES(?,?,?,?)",
                     st.now().isoformat(timespec="seconds"), ru, len(to), json.dumps(to))
        for uid in to:
            one(uid, can[uid]["name"] or "", can[uid]["lang"], mid)
        return self.a_clients(user, {})

    def a_visit(self, user, p):
        """После визита: сколько клиент заплатил или что он не пришёл. Клиенту ничего не отправляется."""
        st, now = self.st, self.st.now()
        b = st.one("SELECT * FROM bookings WHERE id=? AND status IN ('active','noshow')", p.get("id"))
        if not b:
            raise Oops("Запись не найдена.")
        if (b["date"], b["start"]) > (now.date().isoformat(), now.hour * 60 + now.minute):
            raise Oops("Этот визит ещё не начался.")
        paid = p.get("paid")
        if paid is not None and (isinstance(paid, bool) or not isinstance(paid, int) or not 0 <= paid < 10**10):
            raise Oops("Сумма должна быть числом.")
        st.run("UPDATE bookings SET paid=?,status=? WHERE id=?", paid, "active" if p.get("came", True) else "noshow", b["id"])
        return self.a_clients(user, {})

    def a_request_done(self, user, p):
        self.st.run("UPDATE requests SET status='done' WHERE id=?", p.get("id"))

    def a_services(self, user, p):
        sections = {s["id"] for s in self.st.get("sections")}
        out, seen = [], set()

        def ident(v):
            v = str(v or "")
            if not re.fullmatch(r"[a-z0-9]{1,24}", v) or v in seen:
                v = secrets.token_hex(5)
            seen.add(v)
            return v
        for s in list(p.get("services") or [])[:60]:
            vs = []
            for v in list(s.get("variants") or [])[:20]:
                prices = (list(v.get("prices") or []) + [None] * 3)[:3]
                tops = (list(v.get("prices_to") or []) + [None] * 3)[:3]
                for x in [v.get("price"), v.get("price_to"), *prices, *tops]:
                    if x is not None and (isinstance(x, bool) or not isinstance(x, int) or not 0 <= x < 10**10):
                        raise Oops("Цена должна быть числом.")
                for lo, hi in [(v.get("price"), v.get("price_to")), *zip(prices, tops)]:
                    if hi is not None and lo is None:
                        raise Oops("Впишите и цену «от», не только «до».")
                    if hi is not None and hi < lo:
                        raise Oops("Цена «до» не может быть меньше цены «от».")
                kind = "color" if v.get("kind") == "color" else "cut"
                durs = v.get("durs") if v.get("by_length") else None
                if durs:
                    if not isinstance(durs, list) or len(durs) != 3:
                        raise Oops("Укажите время для каждой длины волос.")
                    durs = [minutes(x, 5, 720) for x in durs]
                vs.append({"id": ident(v.get("id")), "name": text(v.get("name"), 60) or text(s.get("name"), 60),
                           "dur": max(durs) if durs else minutes(v.get("dur"), 5, 720), "durs": durs or None, "price": v.get("price"), "from": bool(v.get("from")),
                           "by_length": bool(v.get("by_length")), "prices": prices,
                           "price_to": v.get("price_to"), "prices_to": tops,
                           "kind": kind, "complex": bool(v.get("complex")) and kind == "color",
                           "prep": v["prep"] if v.get("prep") in PREPS else "",
                           "sum_of": [x for x in list(v.get("sum_of") or [])[:5] if isinstance(x, str)]})
            extras = []
            for e in list(s.get("extras") or [])[:10]:
                x = e.get("price")
                if x is not None and (isinstance(x, bool) or not isinstance(x, int) or not 0 <= x < 10**10):
                    raise Oops("Цена должна быть числом.")
                extras.append({"id": ident(e.get("id")), "name": text(e.get("name"), 60, "Напишите название добавки."),
                               "dur": minutes(e.get("dur"), 0, 720),
                               "dur_color": minutes(e.get("dur_color", e.get("dur")), 0, 720), "price": x})
            if not vs:
                raise Oops("У услуги должен быть хотя бы один вариант.")
            if len(vs) > 1 and len({v["name"] for v in vs}) < len(vs):
                raise Oops("Варианты одной услуги должны называться по-разному.")
            out.append({"id": ident(s.get("id")), "section": s["section"] if s.get("section") in sections else "cut",
                        "name": text(s.get("name"), 60, "Напишите название услуги."), "desc": text(s.get("desc"), 600), "note": text(s.get("note"), 60),
                        "includes": text(s.get("includes"), 600), "photo": photo_ref(s.get("photo")),
                        "active": bool(s.get("active")), "variants": vs, "extras": extras})
        self.st.set("services", out)

    def a_english(self, user, p):
        """Перевод из кабинета. Пустая строка: перевода нет, клиент увидит русский текст."""
        new = p.get("en")
        if not isinstance(new, dict) or len(new) > 400:
            raise Oops("Неверный запрос.")
        self.st.set("en", {**(self.st.get("en") or {}), **{k[:1500]: text(v, 1500) for k, v in new.items()}})
        self.tg.about()

    def a_sections(self, user, p):
        new = {s.get("id"): s for s in p.get("sections") or []}
        out = []
        for s in self.st.get("sections"):
            n = new.get(s["id"], s)
            out.append({"id": s["id"], "title": text(n.get("title"), 40, "Напишите название раздела."),
                        "sub": text(n.get("sub"), 80), "text": text(n.get("text"), 600),
                        "photo": photo_ref(n.get("photo")), "hero": photo_ref(n.get("hero")),
                        "steps": [[text(a, 60), text(b, 300)] for a, b in list(n.get("steps") or [])[:10] if text(a, 60)]})
        self.st.set("sections", out)

    def a_works(self, user, p):
        ids = {s["id"] for s in self.st.get("sections")}
        self.st.set("works", [{"photo": photo_ref(w.get("photo")), "section": w.get("section")}
                              for w in list(p.get("works") or [])[:60] if w.get("section") in ids])

    def a_settings(self, user, p):
        cfg = self.st.cfg
        n = {**cfg, **{k: v for k, v in (p.get("settings") or {}).items() if k in cfg}}
        s, e, c = self.hours({"start": n["day_start"], "end": n["day_end"], "color_end": n["color_end"]})
        try:
            ZoneInfo(str(n["timezone"]))
        except Exception:
            raise Oops("Неверный часовой пояс.")
        contact = re.sub(r"^(https?://)?(t\.me/|@)", "", text(n["contact"], 60))
        if contact and not re.fullmatch(r"\w{4,40}", contact, re.A):
            raise Oops("Ник для связи: латинские буквы, например vadim_hair.")
        out = {"web_on": bool(n["web_on"]), "whatsapp": phone(n["whatsapp"]) if str(n["whatsapp"]).strip() else "", "ask_phone": bool(n["ask_phone"]), "home_photo": photo_ref(n["home_photo"]) or "img/home.jpg", "title_back": text(n["title_back"], 12), "title": text(n["title"], 14, "Напишите заголовок."), "name": text(n["name"], 40, "Напишите имя."), "tagline": text(n["tagline"], 120),
               "address": text(n["address"], 200), "way": text(n["way"], 600), "address_photo": photo_ref(n["address_photo"]),
               "map_url": link(n["map_url"], "Карта"),
               "instagram": link(n["instagram"], "Instagram"), "contact": contact, "timezone": n["timezone"],
               "currency": text(n["currency"], 8), "day_start": s, "day_end": e, "color_end": c,
               "lead_minutes": minutes(n["lead_minutes"], 0, 2880), "horizon_days": minutes(n["horizon_days"], 1, 365),
               "remind_at": minutes(n["remind_at"], 0, 1425)}
        out["len_note"] = text(n["len_note"], 300)
        for k in ("text_hello", "text_other", "text_booked", "text_remind"):
            out[k] = text(n[k], 1500, "Текст не может быть пустым.")
        for k in PREPS:   # пустой текст подготовки значит «не отправлять»
            out["text_prep_" + k] = text(n["text_prep_" + k], 1500)
        self.st.set("settings", out)
        if out["text_hello"] != cfg["text_hello"]:
            self.tg.about()


# ---------------------------------------------------------------- веб-сервер

def make_app(st, tg):
    from aiohttp import web
    api = tg.api = Api(st, tg)
    tg.gcal = gcal.GCal(st, tg)
    client = {k: getattr(api, k) for k in ("boot", "lang", "seen", "tap", "slots", "book", "move", "cancel", "request")}
    admin = {k[2:]: getattr(api, k) for k in dir(api) if k.startswith("a_") and k != "a_booking"}

    def fail(msg, code=400):
        return web.json_response({"error": msg}, status=code)

    def auth(req):
        h = req.headers.get("Authorization", "")
        return check_init(h[4:], tg.token) if h.startswith("tma ") else check_guest(h)

    calls = {}       # сеть -> [минута, сколько обращений]

    def too_fast(user, req):
        """Адрес сети ставит Caddy последним в списке. У IPv6 один дом получает целый блок /64."""
        ip = req.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or req.remote or ""
        user["ip"] = ":".join(ip.split(":")[:4]) if ":" in ip else ip
        now = int(time.time() // 60)
        if len(calls) > 5000:
            calls.clear()
        c = calls.setdefault(user["ip"], [now, 0])
        c[:] = [now, c[1] + 1 if c[0] == now else 1]
        return c[1] > WEB_CALLS

    async def handle(req):
        user = auth(req)
        if not user:
            return fail("Откройте запись заново через бота в Telegram.", 401)
        if user.get("web"):
            if not st.cfg["web_on"]:
                return fail("Запись по этой ссылке сейчас закрыта.", 403)
            if too_fast(user, req):
                return fail("Слишком много обращений. Подождите минуту.", 429)
        area, name = req.match_info.get("area"), req.match_info["name"]
        if area and not tg.is_owner(user["id"]):
            return fail("Кабинет открывается только у хозяина бота.", 403)
        fn = (admin if area else client).get(name)
        if not fn:
            return fail("Не найдено", 404)
        try:
            p = await req.json() if req.can_read_body else {}
            if not isinstance(p, dict):
                raise Oops("Неверный запрос.")
            if name in ("book", "move"):
                await tg.gcal.before_booking()
            res = fn(user, p)      # без await внутри: два клиента не могут занять одно время
            if asyncio.iscoroutine(res):
                res = await res
            if name in ("book", "move", "cancel"):
                tg.gcal.wake.set()
            return web.json_response(api.a_state(user, {}) if area and res is None else res)
        except Oops as e:
            return fail(str(e))
        except (ValueError, TypeError, AttributeError, KeyError, sqlite3.InterfaceError):
            log.exception("неверный запрос %s", name)
            return fail("Неверный запрос.")

    async def upload(req):
        user = auth(req)
        if not user or not tg.is_owner(user["id"]):
            return fail("Нет доступа", 403)
        body = await req.read()
        if not body.startswith(b"\xff\xd8\xff"):
            return fail("Не получилось прочитать фото.")
        name = secrets.token_hex(8) + ".jpg"
        (DATA / "photos" / name).write_bytes(body)
        return web.json_response({"photo": "photos/" + name})

    def page(name):
        async def h(req):
            return web.FileResponse(ROOT / "web" / name)
        return h

    async def home(req):
        """Главная страница. Название и фото нужны, чтобы ссылка в WhatsApp выглядела карточкой."""
        cfg, t = st.cfg, lambda s: html.escape(st.tr(s, "en"))
        body = (ROOT / "web" / "index.html").read_text("utf-8")
        for k, v in {"%TITLE%": f'{t(cfg["name"])} · {t(cfg["tagline"])}', "%IMAGE%": f'{tg.base}/{cfg["home_photo"]}'}.items():
            body = body.replace(k, v)
        return web.Response(text=body, content_type="text/html")

    @web.middleware
    async def headers(req, handler):
        r = await handler(req)
        static = req.path.startswith(("/fonts/", "/img/", "/photos/"))
        r.headers["Cache-Control"] = "public, max-age=604800" if static else "no-cache"
        r.headers["X-Content-Type-Options"] = "nosniff"
        return r

    app = web.Application(middlewares=[headers], client_max_size=6 * 1024 * 1024)
    app.router.add_get("/", home)
    app.router.add_get("/admin", page("admin.html"))
    app.router.add_get("/health", lambda r: _ok(web))
    app.router.add_post("/api/upload", upload)
    app.router.add_post("/api/{name}", handle)
    app.router.add_post("/api/{area:admin}/{name}", handle)
    app.router.add_static("/photos", DATA / "photos")
    for f in ("style.css", "common.js", "en.js", "warp.js", "app.js", "admin.js"):
        app.router.add_get("/" + f, page(f))
    app.router.add_static("/fonts", ROOT / "web" / "fonts")
    app.router.add_static("/img", ROOT / "web" / "img")
    return app


async def _ok(web):
    return web.Response(text="booking ok")


async def serve():
    import aiohttp
    from aiohttp import web
    env = read_env()
    if not env.get("BOT_TOKEN") or not env.get("BASE_URL"):
        sys.exit("Сначала выполните установку: bash install.sh")
    st = Store()
    tg = Telegram(st, env)
    tg.session = aiohttp.ClientSession()
    runner = web.AppRunner(make_app(st, tg), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()
    log.info("работаю на порту %s", PORT)
    await asyncio.gather(tg.poll_loop(), tg.outbox_loop(), tg.tick_loop(), tg.gcal.loop())


# ---------------------------------------------------------------- установка

def get_me(token):
    try:
        with urllib.request.urlopen(f"{TG_API}/bot{token}/getMe", timeout=20) as r:
            return json.load(r)["result"]
    except Exception:
        return None


def setup():
    env = read_env()
    me = get_me(env["BOT_TOKEN"]) if env.get("BOT_TOKEN") else None
    while not me:
        token = input("Вставьте код (token) НОВОГО бота от @BotFather и нажмите Enter: ").strip()
        me = get_me(token) if re.fullmatch(r"\d+:[\w-]+", token) else None
        if me:
            env["BOT_TOKEN"] = token
        else:
            print("Код не подошёл. Скопируйте его из BotFather целиком и попробуйте ещё раз.")
    if len(sys.argv) > 2:
        env["BASE_URL"] = sys.argv[2]
    write_env(env)
    print(f'Бот @{me["username"]} подключён.')
    return me


def owner_link():
    st, env = Store(), read_env()
    me = get_me(env.get("BOT_TOKEN", ""))
    if not me:
        sys.exit("Нет связи с ботом. Проверьте код бота: bash install.sh")
    code = secrets.token_urlsafe(16)
    st.set("owner_code", code)
    print(f'\n👉 Откройте эту ссылку в СВОЁМ Telegram и нажмите «Старт» (никому её не пересылайте):\n\n'
          f'   https://t.me/{me["username"]}?start=own_{code}\n')


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "setup":
        setup()
    elif cmd == "owner":
        owner_link()
    elif cmd == "has-owner":
        sys.exit(0 if Store().get("owner") else 1)
    else:
        try:
            asyncio.run(serve())
        except KeyboardInterrupt:
            pass
