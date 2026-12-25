"""Связь с Google Календарём через скрипт gcal.gs, который живёт в аккаунте Вадима.

Бот раз в минуту (и прямо перед подтверждением записи) отправляет скрипту свои изменения и получает
все события. В салоне два кресла: клиенту время закрыто, если у Вадима есть своя запись или если
одновременно записаны двое других мастеров.
"""
import asyncio
import hashlib
import html
import json
import logging
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("gcal")
ROOT = Path(__file__).parent
TEST_URL = os.environ.get("BOOKING_GS_TEST", "")       # только для проверок
URL = re.compile(r"https://script\.google\.com/(a/)?macros/([\w.-]+/)?s/[\w-]+/exec")
CHAIRS = 2             # кресел в салоне: коллеги могут занять все, кроме одного
EVERY = 60             # как часто сверяемся, секунд
SILENCE = 1800         # через сколько секунд без связи предупредить Вадима

SCHEMA = """
CREATE TABLE IF NOT EXISTS gevents(date TEXT, start INT, end INT, all_day INT, mine INT, who TEXT, title TEXT, gid TEXT);
CREATE INDEX IF NOT EXISTS gev_date ON gevents(date);
"""
ERRORS = {
    "key": "Код в Google старый. Скопируйте код заново, вставьте его в скрипт и опубликуйте новую версию.",
    "no calendar": "Не нашёл календарь с таким названием. Проверьте название: оно должно совпадать буква в букву.",
    "access": "Скрипт не отвечает боту. При публикации в поле «У кого есть доступ» должно стоять «Все».",
    "net": "Google сейчас не отвечает. Попробуйте ещё раз через минуту.",
}


class Trouble(Exception):
    pass


def sign(b):
    return f'{b["date"]} {b["start"]} {b["end"]} {b["name"]} · {b["title"]}'


def spans(rows):
    """Промежутки, когда кресел не осталось: одновременно заняты CHAIRS разных мастеров, не считая Вадима."""
    points = sorted({p for r in rows for p in (r["start"], r["end"])})
    out = []
    for a, b in zip(points, points[1:]):
        if len({r["who"] for r in rows if r["start"] < b and r["end"] > a}) >= CHAIRS:
            if out and out[-1][1] == a:
                out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
    return out


def google_day(st, d):
    """Что Google Календарь закрывает в этот день: (весь день, свои записи, время без свободного кресла)."""
    rows = st.rows("SELECT * FROM gevents WHERE date=? ORDER BY start", d)
    own, closed = [], False
    for r in rows:
        if not r["mine"]:
            continue
        b = st.one("SELECT * FROM bookings WHERE gid=?", r["gid"]) if r["gid"] else None
        if b and (b["status"] != "active" or (b["date"], b["start"], b["end"]) == (r["date"], r["start"], r["end"])):
            continue        # эту запись бот поставил сам, она уже учтена
        if r["all_day"]:
            closed = True
        else:
            own.append(r)
    return closed, own, spans([r for r in rows if not r["mine"] and not r["all_day"]])


def as_booking(r):
    """Своя запись из Google: услуга неизвестна, поэтому вид определяем по длительности."""
    n = r["end"] - r["start"]
    return {"start": r["start"], "end": r["end"], "kind": "color" if n >= 135 else "cut", "complex": int(n >= 270)}


class GCal:
    def __init__(self, st, tg):
        self.st, self.tg = st, tg
        self.wake, self.lock = asyncio.Event(), asyncio.Lock()
        self.fresh, self.down = 0.0, None       # когда сверились; с какого времени нет связи
        self.told, self.missing = False, {}
        self.jobs = set()

    # -------- настройки

    @property
    def conf(self):
        return self.st.get("gcal") or {"name": "Студия Дананг", "url": "", "key": ""}

    @property
    def on(self):
        return bool(self.conf["url"])

    def status(self):
        c = self.conf
        return {"on": self.on, "name": c["name"], "at": c.get("at", ""), "error": self.down is not None and self.on}

    def code(self, name):
        c = self.conf
        c["name"], c["key"] = name, c["key"] or secrets.token_urlsafe(24)
        self.st.set("gcal", c)
        safe = name.replace("\\", "").replace("'", "\\'")
        return (ROOT / "gcal.gs").read_text("utf-8").replace("%KEY%", c["key"]).replace("%NAME%", safe)

    async def connect(self, url):
        c = self.conf
        if not (URL.fullmatch(url) or TEST_URL and url.startswith(TEST_URL)):
            raise Trouble("Это не та ссылка. Она начинается с https://script.google.com/ и заканчивается на /exec")
        if not c["key"]:
            raise Trouble("Сначала скопируйте код и вставьте его в Google.")
        async with self.lock:
            await self.exchange({**c, "url": url})
            self.st.set("gcal", {**self.conf, "url": url})
        self.wake.set()

    def disconnect(self):
        """Записи в Google остаются как есть, бот просто перестаёт их учитывать."""
        self.st.set("gcal", {**self.conf, "url": ""})
        self.st.run("DELETE FROM gevents")
        self.down, self.told = None, False

    # -------- обмен

    async def ask(self, c, body):
        import aiohttp
        try:
            async with self.tg.session.post(c["url"], data=json.dumps({"key": c["key"], **body}),
                                            headers={"Content-Type": "text/plain"},
                                            timeout=aiohttp.ClientTimeout(total=60)) as r:
                raw = await r.text()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise Trouble(ERRORS["net"])
        try:
            res = json.loads(raw)
        except ValueError:
            raise Trouble(ERRORS["access"])
        if res.get("error"):
            log.warning("скрипт Google: %s", res["error"][:200])
            raise Trouble(ERRORS.get(res["error"], ERRORS["net"]))
        return res

    def ms(self, d, m):
        z = ZoneInfo(self.st.cfg["timezone"])
        return int((datetime.combine(date.fromisoformat(d), datetime.min.time(), z) + timedelta(minutes=m)).timestamp() * 1000)

    async def exchange(self, c):
        """Один обмен: отправить изменения бота, забрать все события, заметить правки Вадима в Google."""
        st = self.st
        today = st.now().date()
        till = today + timedelta(days=st.cfg["horizon_days"] + 1)
        rows = st.rows("SELECT * FROM bookings WHERE date>=? AND (status IN ('active','noshow') OR gid<>'')", today.isoformat())
        sent = {b["id"]: sign(b) for b in rows if b["status"] == "active"}
        put = [b for b in rows if b["status"] == "active" and sent[b["id"]] != b["gsig"]][:20]
        drop = [b for b in rows if b["status"] == "cancelled"][:20]
        res = await self.ask(c, {
            "from": self.ms(today.isoformat(), 0), "to": self.ms(till.isoformat(), 0), "del": [b["gid"] for b in drop],
            "put": [{"n": b["id"], "id": b["gid"], "title": f'{b["name"]} · {b["title"]}',
                     "start": self.ms(b["date"], b["start"]), "end": self.ms(b["date"], b["end"])} for b in put]})
        for b in put:
            if gid := res["ids"].get(str(b["id"])):
                st.run("UPDATE bookings SET gid=?,gsig=?,gask='' WHERE id=?", gid, sent[b["id"]], b["id"])
        for b in drop:
            st.run("UPDATE bookings SET gid='',gsig='' WHERE id=? AND status='cancelled'", b["id"])
        self.save(res["events"])
        moved = {b["id"] for b in put}
        for b in rows:      # только записи, которые за время обмена не менялись
            now = st.one("SELECT * FROM bookings WHERE id=?", b["id"])
            if b["id"] in moved or b["status"] != "active" or now["status"] != "active" or sign(now) != sent[b["id"]] \
                    or not now["gid"] or b["date"] >= till.isoformat():
                continue
            self.compare(now)
        self.fresh = time.monotonic()
        self.st.set("gcal", {**self.conf, "at": st.now().isoformat(timespec="minutes")})

    def save(self, events):
        z, out = ZoneInfo(self.st.cfg["timezone"]), []
        for e in events:
            who = "" if e["mine"] else hashlib.sha256((e["by"] or "?").encode()).hexdigest()[:12]
            base = (int(e["mine"]), who, str(e["title"])[:200], e["id"])
            if e["all"]:
                d, last = date.fromisoformat(e["start"]), date.fromisoformat(e["end"])
                while True:
                    out.append((d.isoformat(), 0, 1440, 1, *base))
                    d += timedelta(days=1)
                    if d >= last:
                        break
                continue
            a, b = (datetime.fromtimestamp(e[k] / 1000, z).replace(tzinfo=None) for k in ("start", "end"))
            while a < b:        # событие через полночь делим по дням
                night = datetime.combine(a.date() + timedelta(days=1), datetime.min.time())
                stop = min(b, night)
                m = lambda t: t.hour * 60 + t.minute
                out.append((a.date().isoformat(), m(a), 1440 if stop == night else m(stop), 0, *base))
                a = stop
        self.st.replace_all("gevents", out)

    # -------- Вадим изменил запись бота прямо в Google

    def compare(self, b):
        e = self.st.one("SELECT * FROM gevents WHERE gid=? AND all_day=0", b["gid"])
        if e and (e["date"], e["start"], e["end"]) == (b["date"], b["start"], b["end"]):
            self.missing.pop(b["id"], None)
            if b["gask"]:
                self.st.run("UPDATE bookings SET gask='' WHERE id=?", b["id"])
            return
        if not e:
            self.missing[b["id"]] = self.missing.get(b["id"], 0) + 1
            if self.missing[b["id"]] < 2:       # один раз могло просто не прийти
                return
        state = f'{e["date"]} {e["start"]} {e["end"]}' if e else "нет"
        if b["gask"] == state:
            return
        self.st.run("UPDATE bookings SET gask=? WHERE id=?", state, b["id"])
        from app import card, day_ru, hm
        client = "Клиент получит сообщение." if b["tg_id"] > 0 else "Я пришлю вам готовое сообщение для WhatsApp." if b["tg_id"] \
            else "Клиент записан вручную, предупредите его сами."
        if e:
            self.tg.send(self.tg.owner, f'<b>Вы перенесли запись в Google Календаре</b>\n\n{card(b)}\n\nВ Google теперь: '
                         f'{day_ru(e["date"])}, {hm(e["start"])}–{hm(e["end"])}\n\nПеренести её и в боте? {client}',
                         [[{"text": "Да, перенести", "callback_data": f'gmove:{b["id"]}'}],
                          [{"text": "Нет, вернуть как было", "callback_data": f'gback:{b["id"]}'}]])
        else:
            self.tg.send(self.tg.owner, f'<b>Вы удалили запись из Google Календаря</b>\n\n{card(b)}\n\n'
                         f'Отменить её и в боте? {client}',
                         [[{"text": "Да, отменить запись", "callback_data": f'gdel:{b["id"]}'}],
                          [{"text": "Нет, вернуть в календарь", "callback_data": f'gback:{b["id"]}'}]])

    def answer(self, api, kind, bid):
        """Вадим нажал кнопку под вопросом. Возвращает короткий ответ."""
        st = self.st
        b = st.one("SELECT * FROM bookings WHERE id=? AND status='active'", bid)
        if not b or not b["gask"]:
            return "Уже решено"
        if kind == "gback":
            if b["gask"] == "нет":
                st.run("UPDATE bookings SET gid='' WHERE id=?", bid)
            st.run("UPDATE bookings SET gsig='',gask='' WHERE id=?", bid)
            res = "Возвращаю как было"
        elif kind == "gmove" and b["gask"] != "нет":
            d, start, end = b["gask"].split()
            api.no_overlap(d, int(start), int(end) - int(start), bid, google=False)
            new = api.do_move(b, d, int(start), int(end) - int(start), by_owner=True)
            st.run("UPDATE bookings SET gsig=?,gask='' WHERE id=?", sign(new), bid)
            res = "Перенесено"
        elif kind == "gdel" and b["gask"] == "нет":
            st.run("UPDATE bookings SET gid='',gsig='',gask='' WHERE id=?", bid)
            api.a_cancel(None, {"id": bid})
            res = "Запись отменена"
        else:
            return "Уже решено"
        self.missing.pop(bid, None)
        self.wake.set()
        return res

    # -------- работа по кругу

    async def sync(self):
        async with self.lock:
            c = self.conf
            if not c["url"]:
                return
            try:
                await self.exchange(c)
            except Exception as e:
                if not isinstance(e, Trouble):
                    log.exception("сверка с Google")
                self.down = self.down or time.monotonic()
                if not self.told and time.monotonic() - self.down > SILENCE:
                    self.told = True
                    self.tg.send(self.tg.owner, "<b>Нет связи с Google Календарём</b>\n\n" + html.escape(str(e) if isinstance(e, Trouble) else ERRORS["net"])
                                 + "\n\nПока связи нет, бот помнит последние записи из календаря, но новых не видит. Проверка: «Настройки» → «Google Календарь».")
                raise
            if self.told:
                self.tg.send(self.tg.owner, "Связь с Google Календарём восстановилась.")
            self.down, self.told = None, False

    async def before_booking(self, limit=8):
        """Свежие данные перед подтверждением записи. Google молчит: берём то, что знаем."""
        if not self.on or time.monotonic() - self.fresh < 5:
            return
        job = asyncio.ensure_future(self.sync())
        self.jobs.add(job)
        job.add_done_callback(lambda j: (self.jobs.discard(j), j.cancelled() or j.exception()))
        try:
            await asyncio.wait_for(asyncio.shield(job), limit)
        except Exception:
            pass

    async def loop(self):
        fails = 0
        while True:
            self.wake.clear()
            try:
                await self.sync()
                fails = 0
            except Exception:
                fails += 1
            try:
                await asyncio.wait_for(self.wake.wait(), min(600, EVERY * 2 ** min(fails, 4)))
            except asyncio.TimeoutError:
                pass
