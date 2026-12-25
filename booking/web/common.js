"use strict";
const tg = window.Telegram && window.Telegram.WebApp;
// Клиент без Telegram. Вместо аккаунта у него секретный код: хранится в браузере и стоит в личной ссылке на запись.
const WEB = !!window.WEB;
let fromLink = false;
const GUEST = WEB ? (() => {
  const m = /^#k=([\w-]{43})$/.exec(location.hash);
  let k = m && m[1];
  fromLink = !!m;
  try { k = k || localStorage.getItem("guest"); } catch (e) { /* хранилище закрыто: поможет личная ссылка */ }
  if (!/^[\w-]{43}$/.test(k || "")) k = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=/g, "");
  try { localStorage.setItem("guest", k); } catch (e) { /* то же */ }
  if (m) history.replaceState(null, "", location.pathname);
  return k;
})() : "";
const $app = document.getElementById("app");
const WD = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];
const WDF = ["Воскресенье", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота"];
const MON = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
const MONS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
const MONN = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];

// Язык клиента. T("русский текст") возвращает английский, если он выбран. Кабинет всегда на русском.
let LANG = "ru";
const EN = {};       // слова интерфейса из en.js и перевод текстов Вадима с сервера
const T = s => LANG === "en" ? EN[s] || s : s;
const DAY_EN = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MON_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

// h("div", {class: "x", onclick: f}, дети). Тексты всегда вставляются как текст, не как HTML.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked") el.checked = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat(3)) if (c || c === "0") el.append(c);
  if (tag === "select" && attrs && attrs.value != null) el.value = attrs.value;
  return el;
}
const ICON = {right: "M9 6l6 6-6 6", back: "M15 6l-6 6 6 6", arrow: "M5 12h14M13 6l6 6-6 6"};
function icon(n, size = 18) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 2, "aria-hidden": true})) s.setAttribute(k, v);
  const p = document.createElementNS(s.namespaceURI, "path"); p.setAttribute("d", ICON[n]); s.append(p);
  return s;
}
const hm = m => Math.floor(m / 60) + ":" + String(m % 60).padStart(2, "0");
const dur = m => [m >= 60 && Math.floor(m / 60) + " " + T("ч"), m % 60 && (m % 60) + " " + T("мин")].filter(Boolean).join(" ");
const D = s => new Date(s + "T12:00:00");
const iso = d => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
const wdShort = s => LANG === "en" ? DAY_EN[D(s).getDay()].slice(0, 3) : WD[D(s).getDay()];
const monShort = s => LANG === "en" ? MON_EN[D(s).getMonth()].slice(0, 3) : MONS[D(s).getMonth()];
const dayFull = s => LANG === "en" ? `${DAY_EN[D(s).getDay()]}, ${D(s).getDate()} ${MON_EN[D(s).getMonth()]}` : `${WDF[D(s).getDay()]}, ${D(s).getDate()} ${MON[D(s).getMonth()]}`;
const dayShort = s => `${wdShort(s)}, ${D(s).getDate()} ${monShort(s)}`;
const LEN = ["Короткие", "Средние", "Длинные"];
const pricesOf = v => (v.by_length ? v.prices : [v.price]).filter(x => x != null);
// Цена варианта. Для окрашивания она зависит от длины волос: пока длина не выбрана, цены нет.
function money(v, cur, len) {
  const by = v.by_length, one = by ? (len == null ? null : v.prices[len]) : v.price;
  return one == null ? "" : range(one, by ? v.prices_to[len] : v.price_to, v.from, cur);
}
const digits = n => String(n).replace(/\B(?=(\d{3})+$)/g, "\u00a0");
const sum = (n, from, cur) => (from ? T("от") + " " : "") + digits(n) + "\u00a0" + cur;
// «от» и «до»: две разные цены через тире, одинаковые показываем одной.
const range = (a, b, from, cur) => b != null && b > a ? `${digits(a)} – ${digits(b)}\u00a0${cur}` : sum(a, from && b == null, cur);
// Сколько времени прибавляет добавка: вместе с окрашиванием может быть иначе, чем с одной стрижкой.
// Время услуги: у сложных окрашиваний оно зависит от длины волос. Длина не выбрана: «от 4 ч».
const durOf = (v, len) => v.by_length && v.durs ? (len == null ? Math.min(...v.durs) : v.durs[len]) : v.dur;
const durText = (v, len) => (v.by_length && v.durs && len == null ? T("от") + " " : "") + dur(durOf(v, len));
const extraDur = (e, v) => v.kind === "color" ? e.dur_color : e.dur;
const plusDur = m => m ? `+ ${dur(m)}` : T("время не добавляет");
// Первый вариант «Только …» значит, что остальные варианты добавляются к нему: «Мужская стрижка + окрашивание в один тон».
const addable = s => s.variants.length > 1 && /^только /i.test(s.variants[0].name);
const fullName = (s, v) => s.variants.length === 1 || /^только /i.test(v.name) ? T(s.name) : `${T(s.name)}${addable(s) ? " + " : " · "}${T(v.name).toLowerCase()}`;
const plural = (n, a, b, c) => n + " " + (n % 10 === 1 && n % 100 !== 11 ? a : n % 10 > 1 && n % 10 < 5 && (n % 100 < 10 || n % 100 > 20) ? b : c);

async function api(name, body) {
  let r;
  const raw = body instanceof Blob;
  try {
    r = await fetch("api/" + name, {method: "POST", keepalive: name === "tap", body: raw ? body : JSON.stringify(body || {}),
      headers: {Authorization: WEB ? `web ${GUEST} ${(navigator.language || "en").slice(0, 12)}` : "tma " + ((tg && tg.initData) || ""), "Content-Type": raw ? "image/jpeg" : "application/json"}});
  } catch (e) { throw new Error(T("Нет связи. Проверьте интернет и попробуйте ещё раз.")); }
  let j = {};
  try { j = await r.json(); } catch (e) { /* ниже покажем общую ошибку */ }
  if (!r.ok) throw Object.assign(new Error(T(j.error || "Что-то пошло не так. Попробуйте ещё раз.")), {taken: /только что заняли/.test(j.error)});
  return j;
}
let toastTimer;
function toast(msg) {
  document.querySelectorAll(".toast").forEach(x => x.remove());
  const t = h("div", {class: "toast", role: "status"}, msg);
  document.body.append(t);
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.remove(), 4500);
}
// Кнопка на время запроса блокируется, чтобы не записаться дважды.
const busy = fn => async e => {
  const b = e.currentTarget;
  if (b.disabled) return;
  b.disabled = true;
  try { await fn(e); } catch (err) { toast(err.message); } finally { b.disabled = false; }
};
function sheet(...kids) {
  const old = document.activeElement;
  const close = () => { wrap.remove(); if (old && old.isConnected) old.focus(); };
  const wrap = h("div", {class: "sheet", role: "dialog", "aria-modal": true, onclick: e => { if (e.target === wrap) close(); }},
    h("div", {}, kids.map(k => typeof k === "function" ? k(close) : k)));
  document.body.append(wrap);
  return close;
}
const closeSheets = () => document.querySelectorAll(".sheet").forEach(x => x.remove());
function ask(title, text, yes, fn) {
  sheet(h("h2", {}, title), text && h("p", {class: "muted pre"}, text),
    close => h("button", {class: "btn main", onclick: busy(async () => { await fn(); close(); })}, yes),
    close => h("button", {class: "btn", onclick: close}, T("Не надо")));
}
const field = (label, el) => h("label", {class: "f"}, label, el);
const check = (label, on, fn) => h("label", {class: "c"}, h("input", {type: "checkbox", checked: on, onchange: e => fn && fn(e.target.checked)}), h("span", {}, label));
function openLink(url) {
  if (tg && tg.initData) return /^https:\/\/t\.me\//.test(url) ? tg.openTelegramLink(url) : tg.openLink(url);
  window.open(url, "_blank", "noopener");
}
if (tg) {
  tg.ready(); tg.expand();
  const v = n => tg.isVersionAtLeast && tg.isVersionAtLeast(n);
  if (v("6.1")) { tg.setHeaderColor("#484848"); tg.setBackgroundColor("#484848"); }
  if (v("7.7")) tg.disableVerticalSwipes();
  if (v("7.10")) tg.setBottomBarColor("#0a0a0a");
}
// Системная кнопка «Назад» в шапке Telegram.
let backFn = null;
if (tg && tg.isVersionAtLeast && tg.isVersionAtLeast("6.1")) tg.BackButton.onClick(() => document.querySelector(".sheet") ? closeSheets() : backFn && backFn());
// В обычном браузере то же делает его кнопка «Назад»: держим одну лишнюю запись в истории.
let guard = false;
if (WEB) addEventListener("popstate", () => {
  guard = false;
  if (document.querySelector(".sheet")) { closeSheets(); setBack(backFn); } else if (backFn) backFn();
});
function setBack(fn) {
  backFn = fn;
  if (WEB && fn && !guard) { history.pushState(null, ""); guard = true; }
  if (tg && tg.isVersionAtLeast && tg.isVersionAtLeast("6.1")) fn ? tg.BackButton.show() : tg.BackButton.hide();
}
function show(...kids) { closeSheets(); $app.replaceChildren(...kids.flat().filter(Boolean)); window.scrollTo(0, 0); }
const failScreen = e => show(h("div", {class: "page"}, h("h1", {}, T("Не получилось")), h("p", {class: "muted"}, e.message),
  h("button", {class: "btn", onclick: () => location.reload()}, T("Попробовать ещё раз"))));
