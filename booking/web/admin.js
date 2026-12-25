"use strict";
let A, month, editing = false;
const cur = () => A.settings.currency;
const dayRow = d => A.days.find(x => x.date === d);
const on = (list, d) => list.filter(x => x.date === d);
const act = async (name, body) => { A = await api("admin/" + name, body); };
const TIMES = (from, to, step = 15) => { const o = []; for (let m = from; m <= to; m += step) o.push(m); return o; };
const timeSel = (v, from = 360, to = 1440, step = 15) => {
  const list = TIMES(from, to, step); if (v != null && !list.includes(v)) { list.push(v); list.sort((a, b) => a - b); }
  return h("select", {value: String(v)}, list.map(m => h("option", {value: String(m)}, m === 1440 ? "24:00" : hm(m))));
};
const durSel = v => { const l = TIMES(15, 720); if (!l.includes(v)) l.push(v); return h("select", {value: String(v)}, l.sort((a, b) => a - b).map(m => h("option", {value: String(m)}, dur(m)))); };
const num = el => Number(el.value);
const foot = (...k) => h("div", {class: "foot"}, h("div", {}, k));
const backBtn = (text, fn) => { setBack(fn); return h("button", {class: "back", onclick: fn}, icon("back", 16), text); };

const TABS = [["Календарь", () => calendar()], ["Записи", () => list()], ["Клиенты", () => clients()], ["Услуги", () => services()], ["Настройки", () => settings()]];
function view(tab, ...kids) {
  show(...kids, h("nav", {class: "tabs"}, TABS.map(([t, f], i) => h("button", {"aria-current": i === tab ? "page" : null, onclick: () => { editing = false; setBack(null); f(); }},
    t + (i === 1 && A.requests.length ? ` (${A.requests.length})` : "")))));
}

// ---------------------------------------------------------------- календарь
function calendar() {
  setBack(null);
  const y = month.getFullYear(), m = month.getMonth(), first = (new Date(y, m, 1).getDay() + 6) % 7, n = new Date(y, m + 1, 0).getDate();
  const go = k => () => { month = new Date(y, m + k, 1); calendar(); };
  const cells = [];
  for (let i = 0; i < first; i++) cells.push(h("span", {}));
  for (let i = 1; i <= n; i++) {
    const d = iso(new Date(y, m, i, 12)), open = !!dayRow(d), b = on(A.bookings, d).length, cut = on(A.blocks, d).length;
    cells.push(h("button", {class: `cell${open ? " open" : ""}${d === A.today ? " today" : ""}`, "data-date": d, disabled: d < A.today && !b,
      "aria-label": `${dayFull(d)}, ${open ? "рабочий" : "закрыт"}`,
      onclick: busy(async () => {
        if (!editing) return day(d);
        await act("day", {date: d, open: !open}); const top = window.scrollY; calendar(); window.scrollTo(0, top);
        if (open && b) toast(`День закрыт для новых записей. ${plural(b, "запись осталась", "записи остались", "записей осталось")} в силе.`);
      })}, String(i), h("small", {}, b ? plural(b, "зап.", "зап.", "зап.") : open && cut ? "часть" : "")));
  }
  view(0, h("div", {class: "page"},
    h("div", {class: "row between"}, h("button", {class: "btn sm", "aria-label": "Предыдущий месяц", onclick: go(-1)}, icon("back")), h("h2", {}, `${MONN[m]} ${y}`), h("button", {class: "btn sm", "aria-label": "Следующий месяц", onclick: go(1)}, icon("right"))),
    h("div", {class: "cal"}, ["пн", "вт", "ср", "чт", "пт", "сб", "вс"].map(w => h("span", {class: "wd"}, w)), cells),
    editing ? h("p", {}, "Нажимайте на числа: светлая рамка значит «работаю», пунктир «закрыто». Всё сохраняется сразу.")
      : h("p", {class: "muted small"}, "Нажмите на день, чтобы посмотреть записи, закрыть часть дня или изменить часы."),
    h("button", {class: editing ? "btn main" : "btn", onclick: () => { editing = !editing; calendar(); }}, editing ? "Готово" : "Открыть или закрыть дни"),
    !A.days.some(x => x.date >= A.today) && h("div", {class: "card"}, h("b", {}, "Ни один день не открыт"), h("p", {class: "muted small"}, "Пока вы не откроете рабочие дни, клиенты не увидят свободного времени.")),
    A.requests.length > 0 && h("button", {class: "opt", onclick: list}, h("span", {class: "grow"}, `Просят другое время: ${A.requests.length}`), icon("right"))));
}

function day(d) {
  const r = dayRow(d), bks = on(A.bookings, d), bl = on(A.blocks, d);
  const items = [...bks.map(b => ({s: b.start, e: b.end, b})), ...bl.map(x => ({s: x.start, e: x.end, x})), ...on(A.google, d).filter(g => !g.all).map(g => ({s: g.start, e: g.end, g}))];
  const allDay = on(A.google, d).some(g => g.all);
  if (r) {   // свободные промежутки между делами
    let c = r.start;
    for (const i of [...items].sort((a, b) => a.s - b.s)) { if (i.s > c) items.push({s: c, e: Math.min(i.s, r.end)}); c = Math.max(c, i.e); }
    if (c < r.end) items.push({s: c, e: r.end});
  }
  items.sort((a, b) => a.s - b.s);
  const again = () => day(d);
  const shift = k => { const x = D(d); x.setDate(x.getDate() + k); return () => day(iso(x)); };
  view(0, h("div", {class: "page"}, backBtn("Календарь", () => { month = new Date(D(d).getFullYear(), D(d).getMonth(), 1); calendar(); }),
    h("div", {class: "row between"}, h("h2", {class: "grow"}, dayFull(d)), h("button", {class: "btn sm", "aria-label": "Предыдущий день", onclick: shift(-1)}, icon("back")), h("button", {class: "btn sm", "aria-label": "Следующий день", onclick: shift(1)}, icon("right"))),
    r ? h("p", {class: "muted small"}, `Работаю ${hm(r.start)}–${hm(r.end)}, окрашивание до ${hm(r.color_end)}`) : h("p", {class: "muted"}, "День закрыт, клиенты его не видят."),
    r && allDay && h("p", {}, "В Google Календаре на этот день стоит запись «весь день», поэтому клиенты его не видят."),
    h("div", {class: "stack"}, items.map(i => i.b
      ? h("button", {class: "bk client", onclick: () => booking(i.b, again)}, h("span", {class: "t"}, `${hm(i.s)}–${hm(i.e)}`), h("span", {class: "grow"}, h("b", {}, i.b.name), h("br"), h("span", {class: "muted small"}, i.b.title)))
      : i.g ? h("div", {class: "bk closed"}, h("span", {class: "t"}, `${hm(i.s)}–${hm(i.e)}`), h("span", {class: "grow"}, i.g.full ? "Оба кресла заняты коллегами" : [h("b", {}, i.g.text), h("br"), h("span", {class: "small"}, "из Google Календаря")]))
      : i.x ? h("button", {class: "bk closed", onclick: () => ask("Открыть это время?", `${hm(i.s)}–${hm(i.e)}`, "Открыть", async () => { await act("unblock", {id: i.x.id}); again(); })}, h("span", {class: "t"}, `${hm(i.s)}–${hm(i.e)}`), "Закрыто" + (i.x.note ? ": " + i.x.note : ""))
        : h("button", {class: "bk free", onclick: () => add(d, {start: i.s}, again)}, h("span", {class: "t"}, `${hm(i.s)}–${hm(i.e)}`), "Свободно"))),
    h("button", {class: "btn main", onclick: () => add(d, {}, again)}, "Записать клиента"),
    r ? [h("div", {class: "row"}, h("button", {class: "btn half", onclick: () => blockSheet(d, r, again)}, "Закрыть часть дня"), h("button", {class: "btn half", onclick: () => hoursSheet(d, r, again)}, "Часы работы")),
      h("button", {class: "btn", onclick: () => ask("Закрыть весь день?", bks.length ? `${plural(bks.length, "запись останется", "записи останутся", "записей останется")} в силе. Если работать не будете, отмените или перенесите их отдельно.` : "Клиенты не смогут записаться на этот день.", "Закрыть день", async () => { await act("day", {date: d, open: false}); again(); })}, "Закрыть весь день")]
      : d >= A.today && h("button", {class: "btn", onclick: busy(async () => { await act("day", {date: d, open: true}); again(); })}, "Открыть этот день")));
}

function blockSheet(d, r, then) {
  const s = timeSel(r.start), e = timeSel(Math.min(r.start + 120, r.end)), n = h("input", {maxlength: 100});
  sheet(h("h2", {}, "Закрыть часть дня"), h("div", {class: "grid2"}, field("С", s), field("До", e)), field("Заметка для себя (необязательно)", n),
    close => h("button", {class: "btn main", onclick: busy(async () => { await act("block", {date: d, start: num(s), end: num(e), note: n.value}); close(); then(); })}, "Закрыть"), close => h("button", {class: "btn", onclick: close}, "Не надо"));
}
function hoursSheet(d, r, then) {
  const s = timeSel(r.start), e = timeSel(r.end), c = timeSel(r.color_end);
  sheet(h("h2", {}, "Часы работы"), h("p", {class: "muted small"}, "Только для этого дня. Обычные часы меняются в «Настройках»."), h("div", {class: "grid2"}, field("Начало", s), field("Стрижки до", e)), field("Окрашивание до", c),
    close => h("button", {class: "btn main", onclick: busy(async () => { await act("hours", {date: d, start: num(s), end: num(e), color_end: num(c)}); close(); then(); })}, "Сохранить"), close => h("button", {class: "btn", onclick: close}, "Не надо"));
}

// ---------------------------------------------------------------- записи
function contactBtn(b) {
  if (b.tg_id < 0 && b.contact) return h("button", {class: "btn", onclick: () => openLink("https://wa.me/" + b.contact.replace(/\D/g, ""))}, "Написать в WhatsApp");
  if (b.username) return h("button", {class: "btn", onclick: () => openLink("https://t.me/" + b.username)}, "Написать @" + b.username);
  return b.contact && h("button", {class: "btn", onclick: busy(async () => { await navigator.clipboard.writeText(b.contact); toast("Контакт скопирован"); })}, "Скопировать контакт");
}
function booking(b, then) {
  sheet(h("h2", {}, b.name), h("div", {}, h("b", {}, b.title)), h("div", {}, `${dayFull(b.date)}, ${hm(b.start)}–${hm(b.end)}`), b.price && h("div", {class: "muted"}, b.price),
    b.contact && h("div", {}, b.contact), b.comment && h("p", {class: "muted pre"}, b.comment), b.confirmed ? h("p", {class: "small"}, "✓ Клиент подтвердил запись") : null,
    !b.tg_id && h("p", {class: "muted small"}, "Записан вручную: бот ему не пишет."), b.tg_id < 0 && h("p", {class: "muted small"}, "Записался по ссылке, без Telegram. Готовые сообщения для него бот присылает вам."), contactBtn(b),
    past(b) && visitBox(b, () => {}),
    close => past(b) ? null : h("div", {class: "row"}, h("button", {class: "btn half", onclick: () => { close(); moveSheet(b, then); }}, "Перенести"),
      h("button", {class: "btn half", onclick: () => { close(); cancelSheet(b, then); }}, "Отменить")), close => h("button", {class: "btn", onclick: close}, "Закрыть"));
}
const told = b => b.tg_id > 0 ? ", клиент получит сообщение" : b.tg_id < 0 ? ". Текст для WhatsApp пришёл вам в чат" : "";
function cancelSheet(b, then) {
  const n = h("textarea", {maxlength: 500, placeholder: "Например: заболел, напишу вам на неделе"});
  sheet(h("h2", {}, "Отменить запись?"), h("p", {class: "muted"}, `${b.name}, ${dayShort(b.date)}, ${hm(b.start)}`), b.tg_id ? field("Что передать клиенту (необязательно)", n) : null,
    close => h("button", {class: "btn main", onclick: busy(async () => { await act("cancel", {id: b.id, note: n.value}); close(); then(); toast("Отменено" + told(b)); })}, "Да, отменить"), close => h("button", {class: "btn", onclick: close}, "Не надо"));
}
function moveSheet(b, then) {
  const d = h("input", {type: "date", value: b.date, min: A.today}), s = timeSel(b.start), l = durSel(b.end - b.start);
  sheet(h("h2", {}, "Перенести"), h("p", {class: "muted small"}, "Вы можете поставить любое время, бот следит только, чтобы записи не накладывались."), field("День", d), h("div", {class: "grid2"}, field("Начало", s), field("Длительность", l)),
    close => h("button", {class: "btn main", onclick: busy(async () => { await act("move", {id: b.id, date: d.value, start: num(s), dur: num(l)}); const same = d.value === b.date && num(s) === b.start && num(l) === b.end - b.start; close(); then(); toast(same ? "Без изменений" : "Перенесено" + told(b)); })}, "Сохранить"), close => h("button", {class: "btn", onclick: close}, "Не надо"));
}
// Записать клиента вручную: из дня или из просьбы «другое время».
function add(d, init, then) {
  const q = init.request, all = A.services.flatMap(s => s.variants.map(v => ({v, s, t: fullName(s, v)})));
  const picked = new Set(q && q.extras ? q.extras.split(",") : []), xs = h("div", {class: "stack"});
  const sv = h("select", {value: q && all.some(x => x.v.id === q.variant) ? q.variant : all[0].v.id}, all.map(x => h("option", {value: x.v.id}, x.t)));
  const svc = () => all.find(x => x.v.id === sv.value), chosen = () => svc().s.extras.filter(e => picked.has(e.id));
  const lenSel = h("select", {value: String(q && q.length != null ? q.length : 0)}, LEN.map((l, i) => h("option", {value: String(i)}, l))), lenBox = field("Длина волос", lenSel);
  const total = () => durOf(svc().v, num(lenSel)) + chosen().reduce((n, e) => n + extraDur(e, svc().v), 0), len = durSel(total());
  const setLen = () => { const t = total(); if (![...len.options].some(o => o.value === String(t))) len.append(h("option", {value: String(t)}, dur(t))); len.value = String(t); };
  const drawX = () => xs.replaceChildren(...svc().s.extras.map(e => check(`+ ${e.name}`, picked.has(e.id), on => { on ? picked.add(e.id) : picked.delete(e.id); setLen(); })));
  sv.addEventListener("change", () => { drawX(); setLen(); }); drawX();
  const date = h("input", {type: "date", value: d, min: A.today}), s = timeSel(init.start || A.settings.day_start);
  const name = h("input", {value: q ? q.name : "", maxlength: 60}), con = h("input", {value: q ? q.contact : "", maxlength: 100}), user = h("input", {maxlength: 40, placeholder: "@…"}), note = h("input", {maxlength: 500});
  lenSel.addEventListener("change", setLen);
  const vOf = () => all.find(x => x.v.id === sv.value).v, drawLen = () => { lenBox.hidden = !vOf().by_length; };
  sv.addEventListener("change", drawLen); drawLen();
  sheet(h("h2", {}, "Записать клиента"), q && h("p", {class: "muted"}, `Просьба: «${q.text}»`), field("Имя", name), field("Услуга", sv), xs, lenBox, field("День", date), h("div", {class: "grid2"}, field("Начало", s), field("Длительность", len)),
    field("Телефон или WhatsApp (необязательно)", con), !q && field("Ник в Telegram (необязательно)", user), field("Заметка (необязательно)", note),
    h("p", {class: "muted small"}, q ? q.tg_id < 0 ? "Готовое сообщение для WhatsApp бот пришлёт вам в чат." : "Клиент получит сообщение с датой и временем и напоминание накануне." : "Этому клиенту бот не пишет: напомнить нужно самому."),
    close => h("button", {class: "btn main", onclick: busy(async () => {
      await act("book", {variant: sv.value, length: vOf().by_length ? num(lenSel) : null, extras: chosen().map(e => e.id), date: date.value, start: num(s), dur: num(len), name: name.value, contact: con.value, username: user.value, comment: note.value, request: q && q.id});
      close(); q ? day(date.value) : then(); toast("Записано");
    })}, "Записать"), close => h("button", {class: "btn", onclick: close}, "Не надо"));
}

function list() {
  setBack(null);
  const next = A.bookings.filter(b => b.date >= A.today), dates = [...new Set(next.map(b => b.date))];
  view(1, h("div", {class: "page"}, h("h1", {}, "Записи"),
    A.requests.length > 0 && [h("p", {class: "kick"}, "Просят другое время"), A.requests.map(r => h("div", {class: "card"}, h("div", {class: "name"}, r.name), h("div", {class: "muted small"}, r.title), h("p", {class: "pre"}, `«${r.text}»`), r.contact && h("div", {}, r.contact), contactBtn(r),
      h("div", {class: "row"}, h("button", {class: "btn half", onclick: () => add(A.today, {request: r}, list)}, "Записать"), h("button", {class: "btn half", onclick: () => ask("Убрать просьбу?", "Клиент об этом не узнает.", "Убрать", async () => { await act("request_done", {id: r.id}); list(); })}, "Убрать"))))],
    !next.length && h("p", {class: "muted"}, "Будущих записей пока нет."),
    dates.map(d => h("div", {class: "stack"}, h("p", {class: "kick"}, dayFull(d)), on(next, d).map(b => h("button", {class: "bk client", onclick: () => booking(b, list)}, h("span", {class: "t"}, `${hm(b.start)}–${hm(b.end)}`), h("span", {class: "grow"}, h("b", {}, b.name), h("br"), h("span", {class: "muted small"}, b.title))))))));
}

// ---------------------------------------------------------------- клиенты
const past = b => b.date < A.today || b.date === A.today && b.start <= A.now;
const got = b => b.paid != null ? b.paid : b.due;       // вписанная сумма важнее цены услуги
const round = x => x > 1e5 ? Math.round(x / 1e3) * 1e3 : Math.round(x);   // среднее в донгах без лишних цифр
const big = n => digits(n) + "\u00a0" + cur();
let base, tab = "base", span = 30, order = "last", find = "", pickBy = "all";
async function clients() {
  try { base = await api("admin/clients"); } catch (e) { return toast(e.message); }
  setBack(null); openTab();
}
const openTab = () => ({base: people, seen: interest, mail: mailing})[tab]();
const chips = (list, now, fn, two = "") => h("div", {class: "seg" + two}, list.map(([id, t]) => h("button", {"aria-pressed": String(id === now), onclick: () => fn(id)}, t)));
const clientTabs = () => chips([["base", "Кто записался"], ["seen", "Кто заходил"], ["mail", "Рассылка"]], tab, x => { tab = x; openTab(); });

// Сумма визита и отметка, что визита не было.
function visitBox(b, then) {
  const p = h("input", {value: got(b) == null ? "" : String(got(b)), inputmode: "numeric", placeholder: "не указано"});
  const save = came => busy(async () => {
    const paid = came ? readPrice(p) : null;
    base = await api("admin/visit", {id: b.id, paid, came}); Object.assign(b, {paid, status: came ? "active" : "noshow"});
    toast(came ? "Сохранено" : "Отмечено: визита не было"); then();
  });
  return h("div", {class: "stack"}, field(`Оплата, ${cur()}`, p),
    h("div", {class: "row"}, h("button", {class: "btn half", onclick: save(true)}, "Сохранить сумму"), h("button", {class: "btn half", onclick: save(false)}, "Визита не было")));
}
// Итоги по клиенту: визиты, сумма и как часто ходит.
function totals(c, since = "") {
  const been = c.bookings.filter(b => b.status === "active" && past(b) && b.date >= since), next = c.bookings.filter(b => b.status === "active" && !past(b)).pop();
  const sums = been.map(got).filter(x => x != null), days = [...new Set(been.map(b => b.date))].sort();
  const every = days.length > 1 ? Math.round((D(days[days.length - 1]) - D(days[0])) / 864e5 / (days.length - 1)) : null;
  return {been: been.length, next, sum: sums.reduce((a, b) => a + b, 0), avg: sums.length ? round(sums.reduce((a, b) => a + b, 0) / sums.length) : null, empty: been.length - sums.length, last: days[days.length - 1], every};
}
const dayYear = s => `${D(s).getDate()} ${MONS[D(s).getMonth()]} ${D(s).getFullYear()}`;
const visitsWord = n => plural(n, "визит", "визита", "визитов");
// Кого показать в базе и кому слать рассылку. Новый отбор: ещё одна строка здесь.
// since: считать визиты с этого дня; test: подходит ли клиент (c: клиент, t: его итоги за всё время).
const monthsAgo = n => { const d = D(A.today), day = d.getDate(); d.setMonth(d.getMonth() - n); if (d.getDate() !== day) d.setDate(0); return iso(d); };
const been = n => ({since: () => monthsAgo(n), test: (c, t) => t.last >= monthsAgo(n)});
const FILTERS = [
  {id: "all", name: "Все клиенты", test: () => true},
  {id: "m1", name: "Были за последний месяц", ...been(1)},
  {id: "m2", name: "Были за 2 месяца", ...been(2)},
  {id: "m3", name: "Были за 3 месяца", ...been(3)},
  {id: "m6", name: "Были за полгода", ...been(6)},
  {id: "gone", name: "Не были больше 3 месяцев", test: (c, t) => t.last < monthsAgo(3) && !t.next},
  {id: "often", name: "Постоянные: от 3 визитов", test: (c, t) => t.been >= 3},
];
const picked = () => { const f = FILTERS.find(x => x.id === pickBy); return base.clients.filter(c => f.test(c, totals(c))).map(c => ({c, t: totals(c, f.since ? f.since() : "")})); };
const filterSel = then => h("select", {value: pickBy, "aria-label": "Каких клиентов показать", onchange: e => { pickBy = e.target.value; then(); }}, FILTERS.map(f => h("option", {value: f.id}, f.name)));
function people() {
  const all = picked(), box = h("div", {}), add = k => all.reduce((n, x) => n + x.t[k], 0);
  const by = {last: (a, b) => (b.t.last || "").localeCompare(a.t.last || ""), often: (a, b) => b.t.been - a.t.been, sum: (a, b) => b.t.sum - a.t.sum};
  const draw = () => {
    const q = find.trim().toLowerCase().replace(/^@/, ""), l = all.filter(({c}) => !q || [c.name, c.username, c.contact].join(" ").toLowerCase().includes(q)).sort(by[order]);
    box.replaceChildren(...l.map(({c, t}) => h("button", {class: "svc", onclick: () => person(c)}, h("span", {class: "grow"}, h("b", {}, c.name || "Без имени"), h("br"),
      h("span", {class: "muted small"}, [visitsWord(t.been), t.last && "последний " + dayYear(t.last), t.next && "запись на " + dayShort(t.next.date)].filter(Boolean).join(" · "))),
      h("span", {class: "price"}, t.sum ? big(t.sum) : ""), icon("right"))));
    if (!l.length) box.append(h("p", {class: "muted"}, base.clients.length ? "Никого не нашлось." : "Здесь появятся все, кто записался через бота или кого вы записали сами."));
  };
  draw();
  view(2, h("div", {class: "page"}, h("h1", {}, "Клиенты"), clientTabs(), base.clients.length > 0 && [filterSel(people),
    h("div", {class: "card"}, [["Клиентов", String(all.length)], ["Визитов", String(add("been"))], ["Оплачено", big(add("sum"))]].map(([a, b]) => h("div", {class: "row between"}, h("span", {class: "muted"}, a), h("b", {}, b))),
      all.length > 0 && h("button", {class: "btn", onclick: () => { tab = "mail"; mailing(); }}, "Написать этим клиентам")),
    h("input", {value: find, placeholder: "Найти по имени, нику или телефону", "aria-label": "Найти клиента", oninput: e => { find = e.target.value; draw(); }}),
    chips([["last", "Недавние"], ["often", "Чаще ходят"], ["sum", "По сумме"]], order, x => { order = x; people(); })], box));
}
function person(c) {
  const opens = c.tg_id ? base.visits.filter(v => v.tg_id === c.tg_id).reduce((n, v) => n + v.opens, 0) : 0;
  const t = totals(c), one = (a, b) => h("div", {class: "row between"}, h("span", {class: "muted"}, a), h("b", {}, b));
  const again = () => { const x = base.clients.find(y => y.bookings.some(b => b.id === c.bookings[0].id)); x ? person(x) : people(); };
  const word = b => b.status === "cancelled" ? "отменена" : b.status === "noshow" ? "визита не было" : !past(b) ? "будет" : got(b) == null ? "сумма не указана" : big(got(b));
  const off = c.bookings.filter(b => b.status === "cancelled").length, no = c.bookings.filter(b => b.status === "noshow").length;
  view(2, h("div", {class: "page"}, backBtn("Клиенты", people), h("h1", {}, c.name || "Без имени"), c.contact && h("div", {}, c.contact), contactBtn(c),
    h("div", {class: "card"}, one("Визитов", String(t.been)), one("Оплачено всего", t.sum ? big(t.sum) : "нет данных"), t.avg != null && one("В среднем за визит", big(t.avg)),
      t.every && one("Приходит примерно раз в", plural(t.every, "день", "дня", "дней")), t.last && one("Последний визит", dayYear(t.last)), t.next && one("Следующая запись", dayShort(t.next.date)),
      opens > 0 && one("Заходов за 90 дней", String(opens)), off > 0 && one("Отменено записей", String(off)), no > 0 && one("Визитов не было", plural(no, "раз", "раза", "раз"))),
    t.empty > 0 && h("p", {class: "muted small"}, `Без суммы: ${visitsWord(t.empty)}. Нажмите на визит, чтобы вписать.`),
    h("p", {class: "kick"}, "История"), h("div", {}, c.bookings.map(b => h("button", {class: "svc", disabled: !past(b) || b.status === "cancelled", onclick: () =>
      sheet(h("h2", {}, dayYear(b.date)), h("p", {}, b.title), b.price && h("p", {class: "muted"}, `Цена при записи: ${b.price}`), visitBox(b, () => { closeSheets(); again(); }), close => h("button", {class: "btn", onclick: close}, "Закрыть"))},
      h("span", {class: "grow"}, h("b", {}, dayYear(b.date)), h("br"), h("span", {class: "muted small"}, b.title)), h("span", {class: "price"}, word(b)))))));
}
// ---------------------------------------------------------------- рассылка
let letter = {text: "", text_en: "", button: true}, off = new Set();      // off: с кого Вадим снял галочку
const clientsWord = n => plural(n, "клиенту", "клиентам", "клиентам");
function mailing() {
  const l = picked().map(x => x.c), can = l.filter(c => c.tg_id > 0 && !c.muted), hand = l.filter(c => c.tg_id <= 0), muted = l.filter(c => c.muted);
  const to = () => can.filter(c => !off.has(c.tg_id));
  const send = h("button", {class: "btn main", onclick: busy(async () => {
    if (!letter.text.trim()) throw new Error("Напишите текст сообщения.");
    if (!to().length) throw new Error("Выберите, кому отправить.");
    ask(`Отправить ${clientsWord(to().length)}?`, letter.text, "Да, отправить", async () => {
      base = await api("admin/mail", {...letter, to: to().map(c => c.tg_id)});
      letter = {text: "", text_en: "", button: true}; off = new Set(); mailing(); toast("Отправляю. Сколько дошло, видно внизу этой страницы.");
    });
  })});
  const count = h("b", {}), en = h("div", {class: "stack", style: "gap:6px"});
  const draw = () => {
    const n = to().length;
    count.textContent = String(n); send.textContent = n ? `Отправить ${clientsWord(n)}` : "Некому отправить"; en.style.display = to().some(c => c.lang === "en") ? "" : "none";
  };
  en.append(field("Текст на английском", h("textarea", {value: letter.text_en, maxlength: 3000, lang: "en", oninput: e => { letter.text_en = e.target.value; }})),
    h("p", {class: "muted small"}, "Среди выбранных есть клиенты, у которых бот на английском. Если оставить пустым, они получат русский текст."));
  draw();
  const names = (t, x) => x.length > 0 && h("p", {class: "muted small"}, `${t}: ${x.map(c => [c.name || "Без имени", c.contact].filter(Boolean).join(", ")).join("; ")}.`);
  view(2, h("div", {class: "page"}, h("h1", {}, "Клиенты"), clientTabs(), field("Кому", filterSel(() => { off = new Set(); mailing(); })),
    h("div", {class: "card"}, h("div", {class: "row between"}, h("span", {class: "muted"}, "Получат сообщение"), count),
      can.map(c => check(c.name || "Без имени", !off.has(c.tg_id), x => { x ? off.delete(c.tg_id) : off.add(c.tg_id); draw(); })),
      names("Записаны вами вручную, бот написать им не может", hand), names("Отказались от новостей", muted)),
    field("Текст", h("textarea", {value: letter.text, maxlength: 3000, style: "min-height:150px", placeholder: "{имя}, с 10 по 20 января я в отпуске.", oninput: e => { letter.text = e.target.value; }})),
    h("p", {class: "muted small"}, "Вместо {имя} бот подставит имя клиента."), en,
    check("Добавить кнопку «Записаться»", letter.button, x => { letter.button = x; }),
    h("button", {class: "btn", onclick: busy(async () => { await api("admin/mail", {...letter, test: true}); toast("Отправлено вам в чат с ботом."); })}, "Сначала прислать мне"), send,
    base.mailings.length > 0 && [h("p", {class: "kick"}, "Отправленные"), base.mailings.map(m => h("div", {class: "card"}, h("div", {class: "row between"}, h("b", {}, dayYear(m.created.slice(0, 10))), h("span", {class: "muted small"}, m.created.slice(11, 16))), h("p", {class: "pre"}, m.text),
      h("div", {class: "muted small"}, [`Доставлено: ${m.sent} из ${m.total}`, m.failed && `не дошло: ${m.failed}`, m.sent + m.failed < m.total && "ещё отправляется"].filter(Boolean).join(" · "))))]));
}

// Кто заходил и на каком шаге остановился.
const STEPS = ["", "главная страница", "страница услуги", "цена", "выбор времени", "проверка записи"];
let group = "all";
function interest() {
  const from = D(A.today); from.setDate(from.getDate() - span + 1);
  const since = iso(from), who = new Map(), views = new Map();
  for (const v of base.visits.filter(x => x.date >= since)) {   // новые дни идут первыми
    const p = who.get(v.tg_id) || {...v, step: 0, services: [], opens: 0, insta: "", back: 0, wrote: ""};
    p.step = Math.max(p.step, v.step); p.services = [...new Set([...p.services, ...v.services])]; p.opens += v.opens; p.wrote = p.wrote || v.wrote;
    if (v.insta && !p.insta) { p.insta = v.insta; p.back = v.back || p.days > 0; } p.days = (p.days || 0) + 1; who.set(v.tg_id, p);
  }
  for (const c of base.clients) if (who.has(c.tg_id)) { const p = who.get(c.tg_id); p.client = c; const made = c.bookings.map(b => b.created); p.booked = made.some(x => x.slice(0, 10) >= since); p.after = p.insta && made.some(x => x > p.insta); }
  const all = [...who.values()], not = all.filter(p => !p.booked), price = not.filter(p => p.step >= 3), early = not.filter(p => p.step < 3),
    ig = all.filter(p => p.insta), gone = ig.filter(p => !p.booked && !p.back), n = k => all.filter(p => p.booked || p.step >= k).length;
  all.forEach(p => p.services.forEach(s => views.set(s, (views.get(s) || 0) + 1)));
  const bar = (label, x, of = all.length) => h("div", {class: "bar"}, h("div", {class: "row between"}, h("span", {}, label), h("b", {}, String(x))), h("i", {style: `width:${of ? x / of * 100 : 0}%`}));
  const card = p => h("div", {class: "card"}, h("div", {class: "row between"}, h("b", {}, p.client ? p.client.name : p.name || (p.tg_id < 0 ? "Гость по ссылке" : "Без имени")), h("b", {}, plural(p.opens, "заход", "захода", "заходов"))),
    h("div", {class: "muted small"}, ["Последний заход: " + dayShort(p.date), p.client && "есть в базе клиентов"].filter(Boolean).join(" · "), h("br"), "Дальше всего: " + STEPS[p.step], p.insta && [h("br"), p.back ? "Instagram: открыт, потом возврат к записи" : "Instagram: открыт, возврата к записи не было"], p.wrote && [h("br"), "Нажата кнопка «Связаться с Вадимом»"]),
    p.services.length > 0 && h("div", {}, p.services.join(", ")), p.client || p.username ? contactBtn(p.client || p) : h("p", {class: "muted small"}, p.tg_id < 0 ? "Заходил по ссылке без Telegram, контакта нет." : "Ника в Telegram нет, написать нельзя."));
  view(2, h("div", {class: "page"}, h("h1", {}, "Клиенты"), clientTabs(), chips([[7, "7 дней"], [30, "30 дней"], [90, "90 дней"]], span, x => { span = x; interest(); }),
    !all.length ? h("p", {class: "muted"}, "За это время никто не заходил.") : [
      h("div", {class: "card"}, h("div", {class: "row between"}, h("span", {class: "muted"}, "Всего заходов"), h("b", {}, String(all.reduce((x, p) => x + p.opens, 0)))), bar("Открыли запись, человек", all.length), bar("Смотрели услугу", n(2)), bar("Увидели цену", n(3)), bar("Выбирали время", n(4)), bar("Записались", all.filter(p => p.booked).length)),
      views.size > 0 && [h("p", {class: "kick"}, "Что смотрели"), h("div", {class: "card"}, [...views].sort((a, b) => b[1] - a[1]).slice(0, 6).map(([s, x]) => h("div", {class: "row between"}, h("span", {}, s), h("b", {}, String(x)))))],
      h("p", {class: "kick"}, "Instagram"), h("div", {class: "card"}, !ig.length ? h("span", {class: "muted"}, "Из записи в Instagram пока никто не переходил.") : [bar("Перешли в Instagram, человек", ig.length, ig.length), bar("Потом записались", ig.filter(p => p.after).length, ig.length),
        bar("Вернулись, но не записались", ig.filter(p => !p.booked && p.back).length, ig.length), bar("Не вернулись", gone.length, ig.length), ig.some(p => p.booked && !p.after) && bar("Записались ещё до Instagram", ig.filter(p => p.booked && !p.after).length, ig.length)]),
      h("p", {class: "kick"}, `Заходили, но не записались: ${not.length}`),
      not.length > 0 && chips([["all", "Все"], ["price", "Видели цену"], ["early", "Только зашли"], ["gone", "Ушли в Instagram"]], group, x => { group = x; const y = scrollY; interest(); scrollTo(0, y); }, " two"),
      {all: not, price, early, gone}[group].map(card), not.length > 0 && !{all: not, price, early, gone}[group].length && h("p", {class: "muted"}, "Здесь пока никого.")]));
}

// ---------------------------------------------------------------- услуги
const saveServices = l => act("services", {services: l});
const blank = sec => ({id: "", name: "", dur: 90, price: null, price_to: null, prices: [null, null, null], prices_to: [null, null, null], durs: null, by_length: sec === "color", from: false, kind: sec === "color" ? "color" : "cut", complex: false, prep: "", sum_of: []});
const copy = x => JSON.parse(JSON.stringify(x));
function services() {
  setBack(null);
  const noPrice = A.services.some(s => s.active && s.variants.some(v => pricesOf(A.shown[v.id]).length < (v.by_length ? 3 : 1)));
  view(3, h("div", {class: "page"}, h("h1", {}, "Услуги и цены"), noPrice && h("p", {class: "muted"}, "Где цена не указана, клиент её не увидит. Нажмите на услугу, чтобы вписать."),
    A.sections.map(sec => h("div", {}, h("p", {class: "kick", style: "margin-top:8px"}, sec.title), A.services.filter(s => s.section === sec.id).map(s =>
      h("button", {class: "svc" + (s.active ? "" : " off"), onclick: () => editService(copy(s), false)}, h("span", {class: "grow"}, h("b", {}, s.name), s.active ? "" : " (скрыта)", s.variants.map(x => A.shown[x.id]).map(v => h("div", {class: "muted small", style: "margin-top:6px"}, [s.variants.length > 1 && v.name, durText(v, null), v.auto && "цена сложена", !pricesOf(v).length ? "цена не указана" : !v.by_length && money(v, cur())].filter(Boolean).join(" · "),
        v.by_length && pricesOf(v).length > 0 && LEN.map((x, j) => h("div", {}, `${x}: ${money(v, cur(), j) || "не указана"}${v.durs ? " · " + dur(v.durs[j]) : ""}`)))), s.extras.map(e => h("div", {class: "muted small", style: "margin-top:6px"}, `+ ${e.name} · ${plusDur(e.dur)}${e.dur_color !== e.dur ? ` (с окрашиванием ${plusDur(e.dur_color)})` : ""} · ${e.price == null ? "цена не указана" : sum(e.price, false, cur())}`))), icon("right"))),
      h("button", {class: "btn", style: "margin-top:12px", onclick: () => editService({id: "", section: sec.id, name: "", note: "", desc: "", includes: "", photo: "", active: true, variants: [blank(sec.id)], extras: []}, true)}, "Добавить услугу")))));
}
const plusSel = v => { const l = durSel(v || 15); l.prepend(h("option", {value: "0"}, "0 мин")); l.value = String(v); return l; };
const readPrice = el => {
  const raw = el.value.replace(/[\s.,]/g, "");
  if (raw && !/^\d{1,10}$/.test(raw)) throw new Error("Цену пишите только цифрами, например 500000.");
  return raw ? Number(raw) : null;
};
function editService(s, isNew) {
  const name = h("input", {value: s.name, maxlength: 60}), sub = h("input", {value: s.note, maxlength: 60}), desc = h("textarea", {value: s.desc, maxlength: 600}), inc = h("textarea", {value: s.includes, maxlength: 600, placeholder: "Каждый пункт с новой строки"});
  const box = h("div", {class: "stack", style: "gap:14px"}), xbox = h("div", {class: "stack", style: "gap:14px"}), pic = h("div", {class: "row"});
  let edits = [];
  const keep = () => edits.forEach(f => f());
  const drawPic = () => pic.replaceChildren(...[s.photo && h("img", {class: "thumb", src: s.photo, alt: ""}), h("button", {class: "btn half", onclick: () => choosePhoto(p => { s.photo = p; drawPic(); })}, "Выбрать фото")].filter(Boolean));
  const draw = () => {
    edits = [];
    box.replaceChildren(...s.variants.map((v, i) => {
      const n = h("input", {value: v.name, maxlength: 60}), l = durSel(v.dur), ls = LEN.map((_, j) => durSel(v.durs ? v.durs[j] : v.dur)), price = x => h("input", {value: x == null ? "" : String(x), inputmode: "numeric", placeholder: "не указана"}), p = price(v.price), pt = price(v.price_to), pl = v.prices.map(price), plt = v.prices_to.map(price);
      const pair = (label, a, b) => h("div", {class: "stack", style: "gap:6px"}, h("b", {}, label), h("div", {class: "grid2"}, field(`от, ${cur()}`, a), field(`до, ${cur()}`, b)));
      let byDur = !!v.durs;
      const lf = field("Длительность", l), lens = h("div", {class: "stack", style: "gap:6px"}, LEN.map((x, j) => field(`${x}: длительность`, ls[j]))), dw = check("Время зависит от длины волос", byDur, x => { byDur = x; toggle(); });
      const one = field(`Цена, ${cur()}`, p), two = h("div"), three = h("div", {class: "stack"}, LEN.map((x, j) => pair(x, pl[j], plt[j])),
        h("p", {class: "muted small"}, "Если цена одна, впишите её в оба поля."));
      const prep = h("select", {value: v.prep}, h("option", {value: ""}, "Не отправлять"), h("option", {value: "complex"}, "Сложное окрашивание"), h("option", {value: "blond"}, "Total Blonde"));
      const k = h("select", {value: v.complex ? "complex" : v.kind}, h("option", {value: "cut"}, "Стрижка"), h("option", {value: "color"}, "Окрашивание"), h("option", {value: "complex"}, "Сложное окрашивание"));
      // У стрижек одна цена, у окрашиваний «от» и «до».
      const ranged = () => v.by_length || k.value !== "cut", word = check("Писать «от» перед ценой", v.from, x => { v.from = x; });
      const toggle = () => {
        const pairOn = !v.by_length && ranged();
        three.hidden = dw.hidden = !v.by_length; lens.hidden = !v.by_length || !byDur; lf.hidden = !lens.hidden; one.hidden = ranged(); two.hidden = !pairOn; word.hidden = ranged();
        if (pairOn) two.replaceChildren(pair("Цена", p, pt)); else one.append(p);
      };
      k.addEventListener("change", toggle); toggle();
      edits.push(() => {
        Object.assign(v, {name: n.value, dur: num(l), durs: v.by_length && byDur ? ls.map(num) : null, price: readPrice(p), price_to: ranged() ? readPrice(pt) : null, prices: pl.map(readPrice), prices_to: plt.map(readPrice), from: ranged() || v.from, kind: k.value === "cut" ? "cut" : "color", complex: k.value === "complex", prep: prep.value});
      });
      return h("div", {class: "card"}, s.variants.length > 1 && field("Название варианта", n), h("div", {class: "grid2"}, lf, one), check("Цена зависит от длины волос", v.by_length, x => { v.by_length = x; toggle(); }), two, three, dw, lens, v.sum_of.length > 0 && h("p", {class: "muted small"}, "Если оставить пустым, бот сам сложит цену стрижки и цену окрашивания."), word, field("Вид (от него зависит, как бот ставит время)", k), field("Текст подготовки волос после записи", prep),
        s.variants.length > 1 && h("button", {class: "link", onclick: busy(async () => { keep(); s.variants.splice(i, 1); draw(); })}, "Удалить вариант"));
    }), h("button", {class: "btn", onclick: busy(async () => { keep(); if (s.variants.length === 1 && !s.variants[0].name) s.variants[0].name = name.value || "Основной"; s.variants.push(blank(s.section)); draw(); })}, "Добавить вариант"));
  };
  // Добавки: клиент отмечает их вместе с услугой, время и цена прибавляются.
  let xedits = [];
  const keepX = () => xedits.forEach(f => f());
  const drawX = () => {
    xedits = [];
    xbox.replaceChildren(...s.extras.map((e, i) => {
      const n = h("input", {value: e.name, maxlength: 60}), l = plusSel(e.dur), lc = plusSel(e.dur_color), p = h("input", {value: e.price == null ? "" : String(e.price), inputmode: "numeric", placeholder: "не указана"});
      xedits.push(() => Object.assign(e, {name: n.value, dur: num(l), dur_color: num(lc), price: readPrice(p)}));
      return h("div", {class: "card"}, field("Название добавки", n), h("div", {class: "grid2"}, field("Время к стрижке", l), field("Время к окрашиванию", lc)), field(`Прибавить к цене, ${cur()}`, p),
        h("button", {class: "link", onclick: busy(async () => { keepX(); s.extras.splice(i, 1); drawX(); })}, "Удалить добавку"));
    }), h("button", {class: "btn", onclick: busy(async () => { keepX(); s.extras.push({id: "", name: "", dur: 15, dur_color: 15, price: null}); drawX(); })}, "Добавить добавку"));
  };
  draw(); drawX(); drawPic();
  const store = async fn => { const l = copy(A.services); fn(l, l.findIndex(x => x.id === s.id)); await saveServices(l); services(); };
  const swap = k => busy(() => store((l, i) => { let j = i + k; while (l[j] && l[j].section !== s.section) j += k; if (l[j]) [l[i], l[j]] = [l[j], l[i]]; }));
  view(3, h("div", {class: "page"}, backBtn("Услуги", services), h("h1", {}, isNew ? "Новая услуга" : "Услуга"), field("Название", name), check("Показывать клиентам", s.active, x => { s.active = x; }), h("p", {class: "kick"}, "Время и цена"), box, h("p", {class: "kick"}, "Что можно добавить"), xbox,
    field("Пометка под названием (необязательно)", sub), field("Описание (необязательно)", desc), field("Что входит (необязательно)", inc), h("p", {class: "kick"}, "Фото"), pic,
    !isNew && h("div", {class: "row"}, h("button", {class: "btn half", onclick: swap(-1)}, "Выше в списке"), h("button", {class: "btn half", onclick: swap(1)}, "Ниже в списке")),
    !isNew && h("button", {class: "link", onclick: () => ask("Удалить услугу?", "Уже сделанные записи останутся. Если услуга нужна будет позже, лучше просто скройте её.", "Удалить", () => store((l, i) => l.splice(i, 1)))}, "Удалить услугу")),
    foot(h("button", {class: "btn main", onclick: busy(async () => { keep(); keepX(); Object.assign(s, {name: name.value, desc: desc.value, note: sub.value, includes: inc.value}); await store((l, i) => i < 0 ? l.push(s) : (l[i] = s)); toast("Сохранено"); })}, "Сохранить")));
}

// Фото уменьшаем на телефоне, чтобы запись открывалась быстро.
async function shrink(file) {
  const url = URL.createObjectURL(file), img = new Image();
  try { img.src = url; await img.decode(); } catch (e) { throw new Error("Не получилось открыть фото. Попробуйте JPG или PNG."); } finally { URL.revokeObjectURL(url); }
  const k = Math.min(1, 1200 / Math.max(img.width, img.height)), c = h("canvas", {width: Math.round(img.width * k), height: Math.round(img.height * k)});
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  const blob = await new Promise(r => c.toBlob(r, "image/jpeg", 0.82));
  if (!blob) throw new Error("Не получилось обработать фото.");
  return (await api("upload", blob)).photo;
}
function pickFiles(multiple, fn) {
  const f = h("input", {type: "file", accept: "image/*", multiple, style: "display:none", onchange: async () => {
    try { toast("Загружаю…"); const out = []; for (const x of f.files) out.push(await shrink(x)); await fn(out); toast("Фото загружено"); } catch (e) { toast(e.message); } finally { f.remove(); }
  }});
  document.body.append(f); f.click();
}
function choosePhoto(fn) {
  const ready = ["home", "entrance", "barber", "shears", "tools", "scissors", "roundbrush", "brushes", "tubes", "shelf", "wash", "bottles", "toning", "strands", "powder"].map(x => `img/${x}.jpg`);
  sheet(h("h2", {}, "Фото"), close => h("button", {class: "btn main", onclick: () => pickFiles(false, async p => { fn(p[0]); close(); })}, "Загрузить своё"),
    close => h("div", {class: "photos", style: "grid-template-columns:repeat(3,1fr)"}, ready.map(p => h("button", {style: "border:0;padding:0;background:none", onclick: () => { fn(p); close(); }}, h("img", {src: p, alt: "Готовое фото"})))), close => h("button", {class: "btn", onclick: close}, "Закрыть"));
}

// ---------------------------------------------------------------- настройки
const ZONES = [["Asia/Ho_Chi_Minh", "Вьетнам"], ["Asia/Bangkok", "Таиланд"], ["Asia/Makassar", "Бали"], ["Asia/Kuala_Lumpur", "Малайзия"], ["Asia/Singapore", "Сингапур"], ["Asia/Manila", "Филиппины"], ["Asia/Colombo", "Шри-Ланка"], ["Asia/Kolkata", "Индия (Гоа)"], ["Asia/Dubai", "Дубай"], ["Asia/Tbilisi", "Грузия"], ["Asia/Yerevan", "Армения"], ["Europe/Istanbul", "Турция"], ["Asia/Almaty", "Казахстан"], ["Asia/Tashkent", "Узбекистан"], ["Asia/Bishkek", "Киргизия"], ["Europe/Moscow", "Москва"], ["Asia/Yekaterinburg", "Екатеринбург"], ["Asia/Novosibirsk", "Новосибирск"], ["Asia/Vladivostok", "Владивосток"], ["Europe/Belgrade", "Сербия"], ["Europe/Lisbon", "Португалия"], ["Europe/Madrid", "Испания"]];
function settings() {
  setBack(null);
  const go = (t, sub, f) => h("button", {class: "svc", onclick: f}, h("span", {class: "grow"}, h("b", {}, t), h("br"), h("span", {class: "muted small"}, sub)), icon("right"));
  view(4, h("div", {class: "page"}, h("h1", {}, "Настройки"), h("div", {},
    go("О вас", "Заголовок, фон, Instagram, ник для связи", () => form("О вас", [["title", "Заголовок на главной"], ["title_back", "Маленькое слово над заголовком"], ["name", "Имя (в сообщениях и в названии)"], ["tagline", "Короткая фраза под заголовком"], ["home_photo", "Фон главной страницы", "photo"], ["instagram", "Ссылка на Instagram"], ["contact", "Ваш ник в Telegram для личных сообщений"]])),
    go("Адрес салона", "Адрес, как пройти, фото входа, карта", () => form("Адрес салона", [["address", "Адрес"], ["way", "Как пройти", "area"], ["address_photo", "Фото входа", "photo"], ["map_url", "Ссылка на Google Карты"]], "Клиент видит это на странице «Адрес салона», а в чате бот присылает то же самое сообщением.")),
    go("Время работы", "Часы, город, за сколько можно записаться", () => form("Время работы", [["day_start", "Начало дня", "time"], ["day_end", "Стрижки заканчиваются до", "time"], ["color_end", "Окрашивания заканчиваются до", "time"], ["lead_minutes", "На сегодня записывать не позже чем за", "lead"], ["horizon_days", "Показывать дни вперёд на", "horizon"], ["remind_at", "Напоминание накануне в", "time"], ["timezone", "Где вы работаете (часовой пояс)", "zone"], ["currency", "Валюта"]], "Новые часы действуют для дней, которые вы откроете после этого. В уже открытых днях часы меняются в самом дне.")),
    go("Google Календарь", A.gcal.on ? A.gcal.error ? "Сейчас нет связи" : "Подключён" : "Не подключён", google),
    go("Ссылка для WhatsApp", A.settings.web_on ? A.settings.whatsapp ? "Запись для тех, у кого нет Telegram" : "Впишите ваш номер WhatsApp" : "Выключена", webLink),
    go("Доступ и копия базы", A.spare || A.is_spare ? "Запасной аккаунт подключён" : "Запасной аккаунт, файл с клиентами", access),
    go("Тексты", "Приветствие, подтверждение, напоминание, подготовка волос", () => form("Тексты", [["text_hello", "Приветствие в чате", "area"], ["text_booked", "Сообщение после записи", "area"], ["text_remind", "Напоминание накануне", "area"], ["text_prep_complex", "Подготовка к сложному окрашиванию", "area"], ["text_prep_blond", "Подготовка к Total Blonde", "area"], ["text_other", "Пояснение к кнопке «Другое время»", "area"]], "Слова в фигурных скобках бот заменит сам: {имя} {услуга} {дата} {время} {начало} {цена} {адрес}. Их можно переставлять и удалять.")),
    go("Длина волос", "Пояснение под выбором длины", () => form("Длина волос", [["len_note", "Пояснение", "area"]], "Клиент видит этот текст под картинками длины, когда выбирает окрашивание. Пустое поле: пояснения не будет.")),
    go("Английский язык", noEnglish() ? `Без перевода: ${noEnglish()}` : "Перевод названий и текстов для клиентов", english),
    go("Разделы на главной", "Названия, фото, «Как проходит»", sectionsForm), go("Мои работы", A.works.length ? `Фото: ${A.works.length}` : "Пока пусто, раздел клиентам не виден", works)),
    h("button", {class: "btn", onclick: () => { location.href = "/?tg=1"; }}, "Посмотреть, как видит клиент")));
}
// Обычная ссылка на запись: открывается в браузере, Telegram не нужен.
function webLink() {
  const url = A.base + "/", hello = `Hi! You can see my services, prices and free times and book online here: ${url}`;
  const copyBtn = (label, t, main) => h("button", {class: "btn" + (main ? " main" : ""), onclick: busy(async () => { await navigator.clipboard.writeText(t); toast("Скопировано"); })}, label);
  const num = h("input", {value: A.settings.whatsapp, inputmode: "tel", maxlength: 40, placeholder: "+84…"});
  let on = A.settings.web_on;
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, "Ссылка для WhatsApp"),
    h("p", {class: "muted"}, "Для клиентов без Telegram. Ссылка одна для всех, открывается в браузере. У иностранцев сразу на английском."),
    h("div", {class: "card"}, h("p", {style: "word-break:break-all;user-select:all"}, url)), copyBtn("Скопировать ссылку", url, true), copyBtn("Скопировать с текстом на английском", hello),
    h("p", {class: "kick"}, "Ваш номер"), field("WhatsApp с кодом страны", num), h("p", {class: "muted small"}, "Нужен для кнопки «Связаться с Вадимом» на этой странице. Без номера кнопки не будет."),
    check("Принимать записи по ссылке", on, x => { on = x; }),
    h("p", {class: "muted small"}, "Бот не может сам писать в WhatsApp. Подтверждение, напоминание накануне и изменения он пришлёт вам готовым текстом с кнопкой: останется нажать «Отправить».")),
    foot(h("button", {class: "btn main", onclick: busy(async () => { await act("settings", {settings: {whatsapp: num.value, web_on: on}}); settings(); toast("Сохранено"); })}, "Сохранить")));
}
// Всё, что клиент читает на английском: заголовки, разделы, услуги и тексты. Ключ перевода: сам русский текст.
function russian() {
  const c = A.settings, only = l => [...new Set(l)].filter(x => /[а-яё]/i.test(x));
  const groups = [["Главная", [c.title_back, c.title, c.name, c.tagline, c.address, c.way]],
    ["Разделы", A.sections.flatMap(s => [s.title, s.sub, s.text, ...s.steps.flat()])],
    ["Услуги", A.services.filter(s => s.active).flatMap(s => [s.name, ...s.variants.filter(v => s.variants.length > 1 && !/^только /i.test(v.name)).map(v => v.name), ...s.extras.map(e => e.name), s.note, s.desc, s.includes])],
    ["Тексты", [c.len_note, c.text_other, c.text_hello, c.text_booked, c.text_remind, c.text_prep_complex, c.text_prep_blond]]];
  const seen = new Set();
  return groups.map(([t, l]) => [t, only(l).filter(x => !seen.has(x) && seen.add(x))]).filter(g => g[1].length);
}
const noEnglish = () => russian().flatMap(g => g[1]).filter(x => !A.en[x]).length;
function english() {
  const els = [];
  const row = ru => {
    const long = ru.length > 60 || ru.includes("\n"), el = h(long ? "textarea" : "input", {value: A.en[ru] || "", maxlength: 1500, lang: "en", placeholder: "Нет перевода", style: ru.length > 200 ? "min-height:190px" : long ? "min-height:110px" : ""});
    els.push([ru, el]);
    return h("label", {class: "f"}, h("span", {class: "pre"}, ru), el);
  };
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, "Английский язык"),
    h("p", {class: "muted small"}, "Сверху русский текст, под ним перевод. Если вы измените русский текст, перевод к нему нужно вписать здесь заново. Где перевода нет, клиент увидит русский текст. Слова в фигурных скобках не переводите."),
    russian().map(([t, l]) => [h("p", {class: "kick"}, t), l.map(row)])),
    foot(h("button", {class: "btn main", onclick: busy(async () => { await act("english", {en: Object.fromEntries(els.map(([ru, el]) => [ru, el.value]))}); settings(); toast("Сохранено"); })}, "Сохранить")));
}
// ---------------------------------------------------------------- Google Календарь
function google() {
  const name = h("input", {value: A.gcal.name, maxlength: 80}), url = h("input", {placeholder: "https://script.google.com/macros/s/…/exec", maxlength: 400, inputmode: "url"});
  const step = (n, ...k) => h("div", {class: "step"}, h("span", {class: "uh"}, String(n).padStart(2, "0")), h("div", {class: "stack grow", style: "gap:10px"}, k));
  const again = busy(async () => { A = await api("admin/gcal_check"); google(); toast("Всё в порядке, календарь на связи"); });
  const copyCode = h("button", {class: "btn", onclick: busy(async () => { const r = await api("admin/gcal_code", {name: name.value}); await navigator.clipboard.writeText(r.code); toast("Код скопирован"); })}, "Скопировать код");
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, "Google Календарь"), A.gcal.on
    ? [h("div", {class: "card"}, h("b", {}, A.gcal.error ? "Сейчас нет связи" : "Подключён"), h("div", {class: "muted"}, `Календарь «${A.gcal.name}»`), A.gcal.at && h("div", {class: "muted small"}, `Последняя сверка: ${dayShort(A.gcal.at.slice(0, 10))}, ${A.gcal.at.slice(11, 16)}`)),
      h("p", {class: "muted"}, "Записи из бота сами появляются в календаре. Ваши записи в календаре закрывают время в боте. Если одновременно записаны двое коллег, время тоже закрыто."),
      h("button", {class: "btn main", onclick: again}, "Проверить связь"),
      h("button", {class: "btn", onclick: () => ask("Отключить календарь?", "Записи в нём останутся, но бот перестанет их учитывать.", "Отключить", async () => { await act("gcal_off"); google(); })}, "Отключить")]
    : [h("p", {class: "muted"}, "Подключается один раз, лучше с компьютера. Войдите в Google под тем аккаунтом, с которого вносите свои записи."),
      h("div", {}, step(1, h("div", {}, "Проверьте название календаря, буква в букву:"), name, copyCode),
        step(2, h("div", {}, "Откройте script.new, сотрите там всё и вставьте код. Нажмите на значок дискеты.")),
        step(3, h("div", {}, "Рядом с «Выполнить» выберите check, нажмите «Выполнить» и дайте разрешение.")),
        step(4, h("div", {}, "«Начать развертывание» → «Новое развертывание» → «Веб-приложение». «Запуск от имени»: «От моего имени». «У кого есть доступ»: «Все».")),
        step(5, h("div", {}, "Скопируйте ссылку веб-приложения и вставьте сюда:"), url)),
      h("button", {class: "btn main", onclick: busy(async () => { A = await api("admin/gcal_on", {url: url.value.trim()}); google(); toast("Календарь подключён"); })}, "Подключить")]));
}
// ---------------------------------------------------------------- доступ и копия базы
function access() {
  const spareLink = busy(async () => {
    const r = await api("admin/spare", {do: "link"});
    sheet(h("h2", {}, "Запасной аккаунт"), h("p", {class: "muted"}, "Откройте эту ссылку в Telegram со своего второго аккаунта и нажмите «Старт». Ссылка действует час и только один раз. Никому её не давайте: она открывает весь кабинет."), h("p", {style: "overflow-wrap:anywhere"}, r.link),
      h("button", {class: "btn main", onclick: busy(async () => { await navigator.clipboard.writeText(r.link); toast("Ссылка скопирована"); })}, "Скопировать"), close => h("button", {class: "btn", onclick: close}, "Закрыть"));
  });
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, "Доступ и копия базы"),
    h("p", {class: "kick"}, "Запасной аккаунт"),
    A.is_spare ? [h("p", {class: "muted"}, "Вы вошли с запасного аккаунта. Если основной потерян, переведите кабинет сюда: уведомления о записях начнут приходить на этот аккаунт, а старый потеряет доступ."),
      h("button", {class: "btn main", onclick: () => ask("Сделать этот аккаунт основным?", "Старый аккаунт больше не сможет открыть кабинет.", "Да, сделать", async () => { await act("spare", {do: "main"}); access(); toast("Готово"); })}, "Сделать этот аккаунт основным")]
      : [h("p", {class: "muted"}, "Если вы потеряете Telegram, кабинет и база клиентов откроются со второго аккаунта."), A.spare ? h("div", {class: "card"}, h("b", {}, A.spare), h("button", {class: "btn", onclick: () => ask("Убрать запасной аккаунт?", "Он больше не сможет открыть кабинет.", "Убрать", async () => { await act("spare", {do: "remove"}); access(); })}, "Убрать")) : h("button", {class: "btn", onclick: spareLink}, "Подключить запасной")],
    h("p", {class: "kick"}, "Копия базы"), h("p", {class: "muted"}, "Файл с клиентами, телефонами, визитами и суммами. Открывается в Excel и Google Таблицах. По понедельникам бот присылает его сам, на оба аккаунта."),
    h("button", {class: "btn", onclick: busy(async () => { await api("admin/export"); toast("Файл отправлен вам в чат с ботом"); })}, "Прислать файл сейчас"),
    h("p", {class: "kick"}, "Телефон клиента"), check("Спрашивать телефон у всех (необязательное поле)", A.settings.ask_phone, async x => { try { await act("settings", {settings: {ask_phone: x}}); toast("Сохранено"); } catch (e) { toast(e.message); access(); } }),
    h("p", {class: "muted small"}, "У кого нет ника в Telegram, телефон обязателен всегда.")));
}

// Поле с фото: value читается так же, как у обычного поля.
function photoBox(ref) {
  const box = h("div", {class: "row"});
  const draw = r => { box.value = r; box.replaceChildren(...[r && h("img", {class: "thumb", src: r, alt: ""}), h("button", {class: "btn half", type: "button", onclick: () => choosePhoto(draw)}, r ? "Заменить" : "Выбрать фото"), r && h("button", {class: "btn half", type: "button", onclick: () => draw("")}, "Убрать")].filter(Boolean)); };
  draw(ref);
  return box;
}
function form(name, fields, note) {
  const c = A.settings, opt = (v, list) => h("select", {value: String(v)}, (list.some(x => String(x[0]) === String(v)) ? list : [...list, [v, String(v)]]).map(([a, b]) => h("option", {value: String(a)}, b)));
  const els = fields.map(([k, label, type]) => {
    const el = type === "time" ? timeSel(c[k]) : type === "area" ? h("textarea", {value: c[k], maxlength: 1500, style: "min-height:170px"})
      : type === "zone" ? opt(c[k], ZONES) : type === "lead" ? opt(c[k], [[0, "сразу"], [30, "30 минут"], [60, "1 час"], [120, "2 часа"], [180, "3 часа"], [300, "5 часов"]])
        : type === "photo" ? photoBox(c[k]) : type === "horizon" ? opt(c[k], [[14, "2 недели"], [30, "месяц"], [60, "2 месяца"], [90, "3 месяца"]]) : h("input", {value: c[k], maxlength: 500});
    return {k, type, el, label};
  });
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, name), note && h("p", {class: "muted small"}, note), els.map(x => x.type === "photo" ? h("div", {class: "f"}, x.label, x.el) : field(x.label, x.el))),
    foot(h("button", {class: "btn main", onclick: busy(async () => {
      await act("settings", {settings: Object.fromEntries(els.map(x => [x.k, ["time", "lead", "horizon"].includes(x.type) ? num(x.el) : x.el.value]))}); settings(); toast("Сохранено");
    })}, "Сохранить")));
}
function sectionsForm() {
  const l = copy(A.sections), edits = [];
  const blocks = l.map(s => {
    const t = h("input", {value: s.title, maxlength: 40}), sub = h("input", {value: s.sub, maxlength: 80}), tx = h("textarea", {value: s.text, maxlength: 600}), st = h("textarea", {value: s.steps.map(([a, b]) => b ? `${a}: ${b}` : a).join("\n"), style: "min-height:130px", placeholder: "Консультация: подбираем цвет"});
    edits.push(() => Object.assign(s, {title: t.value, sub: sub.value, text: tx.value, steps: st.value.split("\n").filter(x => x.trim()).map(x => { const i = x.indexOf(":"); return i < 0 ? [x.trim(), ""] : [x.slice(0, i).trim(), x.slice(i + 1).trim()]; })}));
    const ph = (k, label) => { const im = h("img", {class: "thumb", src: s[k], alt: ""}); return h("div", {class: "row"}, im, h("button", {class: "btn half", onclick: () => choosePhoto(p => { s[k] = p; im.src = p; })}, label)); };
    return h("div", {class: "card"}, field("Название", t), field("Строка под названием", sub), field("Текст в разделе (необязательно)", tx), field("Как проходит: каждый шаг с новой строки, пояснение после двоеточия", st), ph("photo", "Фото на главной"), ph("hero", "Фото в разделе"));
  });
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, "Разделы"), blocks), foot(h("button", {class: "btn main", onclick: busy(async () => { edits.forEach(f => f()); await act("sections", {sections: l}); settings(); toast("Сохранено"); })}, "Сохранить")));
}
function works() {
  view(4, h("div", {class: "page"}, backBtn("Настройки", settings), h("h1", {}, "Мои работы"), h("p", {class: "muted small"}, "Стрижки и окрашивания показываются отдельно, каждые в своём разделе. Нажмите на фото, чтобы убрать его."),
    A.sections.map(s => h("div", {class: "stack"}, h("p", {class: "kick"}, s.title), h("div", {class: "photos", style: "grid-template-columns:repeat(3,1fr)"}, A.works.map((w, i) => w.section === s.id && h("button", {style: "border:0;padding:0;background:none", onclick: () => ask("Убрать фото?", "", "Убрать", async () => { const l = copy(A.works); l.splice(i, 1); await act("works", {works: l}); works(); })}, h("img", {src: w.photo, alt: "Фото работы"})))),
      h("button", {class: "btn", onclick: () => pickFiles(true, async p => { await act("works", {works: [...A.works, ...p.map(x => ({photo: x, section: s.id}))]}); works(); })}, "Добавить фото")))));
}

act("state").then(() => {
  month = new Date(D(A.today).getFullYear(), D(A.today).getMonth(), 1);
  const q = new URLSearchParams(location.search), r = A.requests.find(x => String(x.id) === q.get("request"));
  if (q.get("request")) { list(); return r ? add(A.today, {request: r}, list) : toast("Эта просьба уже разобрана"); }
  /^\d{4}-\d\d-\d\d$/.test(q.get("day") || "") ? day(q.get("day")) : calendar();
}).catch(failScreen);
