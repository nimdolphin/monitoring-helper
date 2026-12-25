"use strict";
let S, pick = {};      // S: данные с сервера; pick: что выбрал клиент
const cur = () => S.settings.currency;
// Строка в списке раздела: время и цена самой услуги. Цены «от и до» клиент видит уже внутри.
const brief = s => {
  const v = s.variants[0], one = s.variants.length === 1 || addable(s), lo = Math.min(...s.variants.map(x => durOf(x, null)));
  return {dur: one ? durText(v, null) : T("от") + " " + dur(lo), price: one && v.price_to == null ? money(v, cur(), null) : ""};
};
const backBtn = (text, fn) => { setBack(fn); return h("button", {class: "back", onclick: fn}, icon("back", 16), text); };
const foot = (...k) => h("div", {class: "foot"}, h("div", {}, k));
const title = v => [fullName(pick.service, v) + (v.by_length ? `, ${T(LEN[pick.len]).toLowerCase()} ${T("волосы")}` : ""), ...added().map(e => T(e.name).toLowerCase())].join(" + ");
// Картинка длины волос: 0 короткие, 1 средние, 2 длинные.
const hairPic = i => h("img", {class: "hair", src: `img/len-${i}.webp`, alt: ""});
// Для статистики Вадима: до какого шага дошёл человек. Не получилось отправить, и ладно.
const told = new Set();
function seen(step, service) {
  const k = step + ":" + service;
  if (told.has(k)) return;
  told.add(k); api("seen", {step, service}).catch(() => told.delete(k));
}
const tap = what => api("tap", {what}).catch(() => {});
// Ушёл в Instagram. Первое касание страницы после этого значит, что человек вернулся.
function insta() {
  tap("insta"); openLink(S.settings.instagram);
  setTimeout(() => addEventListener("pointerdown", () => tap("back"), {once: true, capture: true}), 600);
}
const added = () => pick.service.extras.filter(e => pick.extras.has(e.id));
// Выбранный вариант вместе с добавками: общее время и общая цена. Если у добавки цена не указана, пишем «от».
const whole = () => {
  const v = pick.variant, ex = added(), open = ex.some(e => e.price == null), plus = ex.reduce((n, e) => n + (e.price || 0), 0);
  const up = x => x == null ? null : x + plus, top = x => open ? null : up(x);
  const more = ex.reduce((n, e) => n + extraDur(e, v), 0);
  return {...v, dur: durOf(v, pick.len) + more, durs: v.durs && v.durs.map(x => x + more), from: v.from || open, price: up(v.price), price_to: top(v.price_to), prices: v.prices.map(up), prices_to: v.prices_to.map(top)};
};
const chosen = () => ({variant: pick.variant.id, length: pick.variant.by_length ? pick.len : null, extras: [...pick.extras]});
const write = () => WEB ? S.settings.whatsapp && h("button", {class: "btn", onclick: () => { tap("write"); openLink("https://wa.me/" + S.settings.whatsapp.slice(1)); }}, T("Связаться с Вадимом"))
  : S.settings.contact && h("button", {class: "btn", onclick: () => { tap("write"); openLink("https://t.me/" + S.settings.contact); }}, T("Связаться с Вадимом"));

function home() {
  document.documentElement.style.setProperty("--home", `url("${S.settings.home_photo}")`);
  setBack(null);
  const langs = h("div", {class: "langs", role: "group", "aria-label": "Язык / Language"}, [["ru", "RU", "Русский"], ["en", "EN", "English"]].map(([id, t, name]) =>
    h("button", {"aria-pressed": String(LANG === id), "aria-label": name, lang: id, onclick: busy(async () => { if (LANG !== id) { use(await api("lang", {lang: id})); home(); } })}, t)));
  show(h("div", {class: "page home"}, langs,
    h("div", {style: "display:flex;flex-direction:column;align-items:center;text-align:center;gap:4px"}, h("div", {class: "logo"}, S.settings.title_back && h("span", {class: "over"}, T(S.settings.title_back)), warpTitle(T(S.settings.title), WARPS.wave)),
      h("p", {class: "muted"}, T(S.settings.tagline))),
    S.bookings.length && h("button", {class: "opt", onclick: my}, h("span", {class: "grow"}, h("b", {}, T("Мои записи")), h("br"),
      h("span", {class: "muted small"}, `${T("Ближайшая")}: ${dayShort(S.bookings[0].date)}, ${hm(S.bookings[0].start)}`)), icon("right")),
    h("div", {class: "secs"}, S.sections.filter(s => S.services.some(x => x.section === s.id)).map(s =>
      h("button", {class: "sec", onclick: () => section(s)}, h("span", {class: "grow"}, h("span", {class: "uh"}, T(s.title)), h("span", {class: "small"}, T(s.sub))), icon("arrow", 22)))),
    write(),
    (hasAddress() || S.settings.instagram) && h("div", {class: "row"},
      hasAddress() && h("button", {class: "btn half", onclick: () => address(T("Главная"), home)}, T("Адрес салона")),
      S.settings.instagram && h("button", {class: "btn half", onclick: insta}, "Instagram"))));
}

const hasAddress = () => S.settings.address || S.settings.map_url;
// Адрес: фото входа, как пройти и карта. Со страницы клиент возвращается туда, откуда пришёл.
function address(from, back) {
  const c = S.settings;
  show(h("div", {class: "page"}, backBtn(from, back), h("h1", {}, T("Адрес салона")),
    c.address_photo && h("img", {class: "wide", src: c.address_photo, alt: T("Вход в салон")}),
    c.address && h("div", {class: "name", style: "font-size:18px"}, T(c.address)), c.way && h("p", {class: "pre"}, T(c.way)),
    c.map_url && h("button", {class: "btn main", onclick: () => openLink(c.map_url)}, "Google Maps"), write()));
}

function section(s) {
  const works = S.works.filter(w => w.section === s.id);
  show(h("div", {class: "hero"}, s.hero && h("img", {src: s.hero, alt: ""}), backBtn(T("Главная"), home), h("div", {class: "cap"}, warpTitle(T(s.title), SECTION_WARPS[S.sections.indexOf(s) % SECTION_WARPS.length], {style: "font-size:clamp(22px,7.6vw,36px)"}))),
    h("div", {class: "page", style: "padding-bottom:40px"},
      s.text && h("p", {class: "muted pre"}, T(s.text)),
      h("div", {}, S.services.filter(x => x.section === s.id).map(x => {
        const m = brief(x);
        return h("button", {class: "svc", onclick: () => service(s, x)},
          h("span", {class: "grow"}, h("b", {}, T(x.name)), h("br"), h("span", {class: "muted small"}, m.dur), x.note && [h("br"), h("span", {class: "muted small"}, T(x.note))]),
          h("span", {class: "price"}, m.price), icon("right"));
      })),
      s.steps.length > 0 && h("div", {class: "stack"}, h("h1", {style: "margin-top:14px"}, T("Как проходит")), h("div", {}, s.steps.map(([a, b], i) =>
        h("div", {class: "step"}, h("span", {class: "uh"}, String(i + 1).padStart(2, "0")), h("div", {}, h("div", {class: "name"}, T(a)), b && h("p", {class: "muted small pre"}, T(b))))))),
      works.length > 0 && h("div", {class: "stack"}, h("h1", {style: "margin-top:14px"}, T("Мои работы")),
        h("div", {class: "photos"}, works.map(w => h("img", {src: w.photo, alt: T("Фото работы"), loading: "lazy"}))),
        S.settings.instagram && h("button", {class: "btn", onclick: insta}, T("Больше работ в Instagram")))));
}

// keep: вернулись назад со следующего экрана, выбор сохраняем.
function service(sec, s, keep) {
  if (!keep) pick = {section: sec, service: s, variant: s.variants[0], len: null, extras: new Set()};
  const opts = h("div", {class: "chips"}), lens = h("div", {class: "stack", style: "gap:14px"}), total = h("div", {class: "row between"});
  const plus = addable(s), more = plus || s.extras.length > 0;
  const wait = () => pick.variant.by_length && pick.len == null;
  const next = h("button", {class: "btn main", onclick: busy(() => wait() ? lens.scrollIntoView({behavior: "smooth", block: "center"}) : times())});
  const draw = () => {
    const v = pick.variant;
    seen(money(whole(), cur(), pick.len) ? 3 : 2, s.id);
    // Основная услуга выбрана сразу, остальное добавляется и убирается нажатием.
    const row = (on, name, sub, price, fn) => h("button", {class: "opt", "aria-pressed": String(on), onclick: () => { fn(); draw(); }},
      more && h("span", {class: "sign"}, on ? "✓" : "+"), h("span", {class: "grow"}, h("b", {}, name), h("br"), h("span", {class: "muted small"}, more && price ? `${sub} · ${price}` : sub)), !more && h("span", {class: "price"}, price));
    opts.replaceChildren(...(plus ? s.variants.slice(1) : s.variants.length > 1 ? s.variants : []).map(x => row(x === v, T(x.name), plus ? `${T("вместе")} ${durText(x, pick.len)}` : durText(x, pick.len), money(x, cur(), pick.len), () => { pick.variant = plus && x === v ? s.variants[0] : x; })),
      ...s.extras.map(e => row(pick.extras.has(e.id), T(e.name), plusDur(extraDur(e, v)), e.price == null ? "" : `+ ${sum(e.price, false, cur())}`, () => { pick.extras.delete(e.id) || pick.extras.add(e.id); })));
    lens.replaceChildren(...(v.by_length ? [h("p", {class: "kick"}, T("Длина волос")), h("div", {class: "lens"}, LEN.map((l, i) =>
      h("button", {class: "opt", "aria-pressed": String(i === pick.len), onclick: () => { pick.len = i; draw(); }},
        hairPic(i), h("b", {}, T(l)))))] : []), ...(S.settings.len_note && (v.by_length || v.price_to != null) ? [h("p", {class: "muted small"}, T(S.settings.len_note))] : []));
    total.replaceChildren(h("span", {class: "muted small"}, durText(whole(), pick.len)), h("b", {}, money(whole(), cur(), pick.len)));
    next.textContent = T(wait() ? "Выберите длину волос" : "Выбрать время");
  };
  draw();
  show(h("div", {class: "hero low"}, s.photo && h("img", {src: s.photo, alt: ""}), backBtn(T(sec.title), () => section(sec))),
    h("div", {class: "page"}, h("h1", {}, T(s.name)), s.note && h("p", {class: "muted small"}, T(s.note)), s.desc && h("p", {class: "muted pre"}, T(s.desc)),
      s.id === "consult" && write(),   // онлайн-консультация идёт в личной переписке
      (s.variants.length > 1 || more) && [h("p", {class: "kick"}, T(more ? "Добавить ещё услугу" : "Выберите вариант")), opts], lens,
      s.includes.trim() && [h("p", {class: "kick"}, T("Что входит")), h("div", {class: "stack"}, T(s.includes).split("\n").filter(x => x.trim()).map(x => h("div", {class: "bul"}, x)))]),
    foot(total, next));
}

// Выбор дня и времени. move: запись, которую переносим.
async function times(move) {
  const r = await api("slots", move ? {booking: move.id} : chosen());
  if (!move) seen(4, pick.service.id);
  const started = r.days.filter(d => d.started), rest = r.days.filter(d => !d.started);
  let day = started[0] || rest[0], slot = null;
  const box = h("div", {class: "stack", style: "gap:14px"}), bar = h("div", {class: "foot"});
  const group = (label, list) => list.length > 0 && [h("p", {class: "kick"}, label), h("div", {class: "days"}, list.map(d =>
    h("button", {class: "day", "aria-pressed": String(d === day), "aria-label": dayFull(d.date), "data-date": d.date, onclick: () => { day = d; slot = null; draw(); }},
      h("span", {}, wdShort(d.date)), h("b", {}, D(d.date).getDate()), h("span", {}, monShort(d.date)))))];
  const slots = (label, list) => list.length > 0 && [label && h("p", {class: "muted small"}, label), h("div", {class: "slots"}, list.map(([t]) =>
    h("button", {class: "slot", "aria-pressed": String(t === slot), onclick: () => { slot = t; draw(); }}, hm(t))))];
  const draw = () => {
    const pos = [...box.querySelectorAll(".days")].map(x => x.scrollLeft);
    const tight = day ? day.slots.filter(x => x[1] === "tight") : [], other = day ? day.slots.filter(x => x[1] !== "tight") : [];
    box.replaceChildren(...[
      !day && h("p", {}, T("Свободного времени на эту услугу сейчас нет.")),
      group(T(rest.length ? "Удобнее всего" : "Выберите день"), started), group(T(started.length ? "Другие дни" : "Выберите день"), rest),
      day && h("h2", {style: "margin-top:8px"}, dayFull(day.date)),
      slots(tight.length && other.length ? T("Лучшее время") : "", tight), slots(tight.length && other.length ? T("Ещё можно") : "", other),
      !move && h("div", {class: "row", style: "margin-top:8px"}, h("button", {class: "btn half", onclick: other_time}, T("Другое время"))),
      write(),
    ].flat(3).filter(Boolean));
    box.querySelectorAll(".days").forEach((x, i) => { x.scrollLeft = pos[i] || 0; });
    bar.replaceChildren(h("div", {}, slot != null && h("div", {class: "row between"}, h("span", {class: "muted small"}, dayShort(day.date)), h("b", {}, `${hm(slot)}–${hm(slot + r.dur)}`)),
      h("button", {class: "btn main", disabled: slot == null, onclick: busy(() => move ? doMove() : confirm(day.date, slot))}, T(move ? "Перенести" : "Далее"))));
  };
  const doMove = async () => {
    try { await api("move", {id: move.id, date: day.date, start: slot}); }
    catch (e) { toast(e.message); return times(move); }
    await reload(); my(); toast(T("Запись перенесена"));
  };
  draw();
  show(h("div", {class: "page"}, move ? backBtn(T("Мои записи"), my) : backBtn(T(pick.service.name), () => service(pick.section, pick.service, true)),
    h("div", {class: "stack"}, h("h1", {}, T(move ? "Новое время" : "Когда удобно?")),
      h("p", {class: "muted small"}, `${move ? move.title : title(pick.variant)}, ${dur(r.dur)}`)), box), bar);
}

// Ник Telegram приходит сам. Телефон спрашиваем только у тех, у кого ника нет: иначе с ними не связаться.
function person() {
  const name = h("input", {value: S.me.name, autocomplete: "name", maxlength: 60, placeholder: T("Имя"), id: "name"});
  const contact = h("input", {value: S.me.contact, autocomplete: "tel", maxlength: 100, placeholder: "+84…", id: "contact"});
  if (WEB) { contact.type = "tel"; contact.placeholder = "+1 555 123 4567"; }
  return {name, contact, data: () => { S.me.name = name.value; S.me.contact = contact.value; return {name: name.value, contact: contact.value}; },
    els: [field(T("Как вас зовут?"), name), S.me.username ? S.settings.ask_phone && field(T("Телефон или WhatsApp (необязательно)"), contact) : field(T(WEB ? "Номер WhatsApp с кодом страны" : "Телефон или WhatsApp"), contact)]};
}

function other_time() {
  const p = person(), wish = h("textarea", {id: "wish", maxlength: 500, placeholder: T("Например: в четверг после 18:00 или в субботу утром")});
  show(h("div", {class: "page"}, backBtn(T("Время"), () => times().catch(failScreen)), h("h1", {}, T("Другое время")),
    h("p", {class: "muted pre"}, T(S.settings.text_other)), field(T("Когда вам удобно?"), wish), p.els),
    foot(h("button", {class: "btn main", onclick: busy(async () => {
      await api("request", {...chosen(), text: wish.value, ...p.data()});
      setBack(home);
      show(h("div", {class: "page"}, h("h1", {}, T("Отправлено")), h("p", {class: "muted"}, T("Я посмотрю своё расписание и напишу вам.")),
        write(), h("button", {class: "btn", onclick: home}, T("На главную"))));
    })}, T("Отправить"))));
}

function confirm(date, start) {
  seen(5, pick.service.id);
  const v = whole(), p = person(), note = h("textarea", {maxlength: 500, id: "note", style: "min-height:70px"});
  show(h("div", {class: "page"}, backBtn(T("Время"), () => times().catch(failScreen)), h("h1", {}, T("Проверьте запись")),
    h("div", {class: "card"}, h("div", {class: "name", style: "font-size:18px"}, title(v)),
      h("div", {}, `${dayFull(date)}, ${hm(start)}–${hm(start + v.dur)}`), S.settings.address && h("div", {class: "muted"}, T(S.settings.address)),
      money(v, cur(), pick.len) && h("div", {class: "row between", style: "border-top:1px solid var(--line);padding-top:12px"}, h("span", {class: "muted"}, T("Оплата на месте")), h("b", {}, money(v, cur(), pick.len)))),
    p.els, field(T("Комментарий (необязательно)"), note),
    h("p", {class: "muted small"}, T(WEB ? "Накануне напомню вам в WhatsApp." : "Накануне в {время} пришлю напоминание.").replace("{время}", hm(S.settings.remind_at)))),
    foot(h("button", {class: "btn main", onclick: busy(async () => {
      if (!p.name.value.trim()) throw new Error(T("Напишите, как вас зовут."));
      let b;
      try { b = await api("book", {...chosen(), date, start, comment: note.value, ...p.data()}); }
      catch (e) { if (e.taken) { toast(e.message); return times(); } throw e; }
      await reload(); done(b);
    })}, T("Записаться"))));
}

const copyMine = async () => {
  const url = `${location.origin}/#k=${GUEST}`;
  try { await navigator.clipboard.writeText(url); toast(T("Ссылка скопирована")); }
  catch (e) { sheet(h("p", {class: "muted"}, T("Скопируйте ссылку:")), h("p", {style: "word-break:break-all;user-select:all"}, url)); }
};
function done(b) {
  setBack(home);
  show(h("div", {class: "page"}, h("div", {class: "stack", style: "align-items:center;gap:14px"}, h("h1", {style: "font-size:clamp(22px,7.4vw,34px)"}, T("Вы записаны"))),
    h("div", {class: "card"}, h("div", {class: "name"}, b.title), h("div", {}, `${dayFull(b.date)}, ${hm(b.start)}–${hm(b.end)}`), S.settings.address && h("div", {class: "muted"}, T(S.settings.address))),
    WEB ? [b.prep && h("div", {class: "card"}, h("p", {class: "pre"}, b.prep)), h("p", {class: "muted"}, T("Сохраните личную ссылку. По ней можно перенести или отменить запись, даже с другого телефона.")),
      h("button", {class: "btn main", onclick: busy(copyMine)}, T("Скопировать ссылку на запись"))] : h("p", {class: "muted"}, T("Подтверждение уже в чате с ботом.")),
    hasAddress() && h("button", {class: "btn", onclick: () => address(T("Запись"), () => done(b))}, T("Адрес салона")),
    h("button", {class: "btn", onclick: my}, T("Мои записи")), write(), h("button", {class: "btn", onclick: home}, T("На главную"))));
}

function my() {
  show(h("div", {class: "page"}, backBtn(T("Главная"), home), h("h1", {}, T("Мои записи")),
    !S.bookings.length && h("p", {class: "muted"}, T("Записей пока нет.")),
    S.bookings.map(b => h("div", {class: "card"}, h("div", {class: "name"}, b.title), h("div", {}, `${dayFull(b.date)}, ${hm(b.start)}–${hm(b.end)}`), b.price && h("div", {class: "muted"}, b.price),
      b.can_change ? h("div", {class: "row"}, h("button", {class: "btn half", onclick: busy(() => times(b))}, T("Перенести")),
        h("button", {class: "btn half", onclick: () => ask(T("Отменить запись?"), `${b.title}\n${dayFull(b.date)}, ${hm(b.start)}`, T("Да, отменить"), async () => { await api("cancel", {id: b.id}); await reload(); my(); toast(T("Запись отменена")); })}, T("Отменить")))
        : h("p", {class: "muted small"}, T("В день записи отменить или перенести её здесь нельзя.")))),
    WEB && S.bookings.length > 0 && h("button", {class: "btn", onclick: busy(copyMine)}, T("Скопировать ссылку на запись")), write(),
    !S.bookings.length && h("button", {class: "btn main", onclick: home}, T("Записаться"))));
}

// Данные с сервера и язык, который клиент выбрал.
function use(data) {
  S = data; LANG = S.lang; Object.assign(EN, S.en);
  document.documentElement.lang = LANG;
  document.title = T("Запись") + " · " + T(S.settings.name);
}
const reload = async () => use(await api("boot"));
// Пока данные не пришли, ошибку покажем на языке Telegram.
const code = WEB ? navigator.language : tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.language_code;
if (code && !/^(ru|uk|be|kk|ky|uz|tg|hy|az|ka)\b/.test(code)) LANG = "en";
reload().then(() => new URLSearchParams(location.search).get("screen") === "my" || fromLink ? my() : home()).catch(failScreen);
