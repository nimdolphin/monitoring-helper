// Связь бота записи с Google Календарём. Код создал бот, менять его не нужно.
// Никому не показывайте: по ключу ниже можно менять записи в календаре.
var KEY = '%KEY%';
var CALENDAR = '%NAME%';

function doPost(e) {
  var out;
  try {
    var q = JSON.parse(e.postData.contents);
    out = q.key === KEY ? work(q) : {error: 'key'};
  } catch (x) {
    out = {error: String(x && x.message || x)};
  }
  return ContentService.createTextOutput(JSON.stringify(out)).setMimeType(ContentService.MimeType.JSON);
}

// Нажмите «Выполнить» с этой функцией один раз, чтобы Google спросил разрешение.
function check() {
  Logger.log('Календарь найден: ' + calendar().getName());
}

function calendar() {
  var found = CalendarApp.getCalendarsByName(CALENDAR);
  if (!found.length) throw new Error('no calendar');
  return found[0];
}

function work(q) {
  var lock = LockService.getScriptLock(), cal = calendar(), ids = {}, me = Session.getEffectiveUser().getEmail().toLowerCase();
  lock.waitLock(20000);
  try {
    q.del.forEach(function (id) {
      var ev = cal.getEventById(id);
      if (ev) try { ev.deleteEvent(); } catch (x) { /* запись уже удалили вручную */ }
    });
    q.put.forEach(function (b) {
      var from = new Date(b.start), to = new Date(b.end), mark = 'Онлайн-запись №' + b.n;
      var ev = b.id ? cal.getEventById(b.id) : null;
      if (ev) {
        ev.setTitle(b.title);
        ev.setTime(from, to);
      } else {
        // если прошлый ответ не дошёл до бота, запись уже есть: вторую не создаём
        ev = cal.getEvents(from, to).filter(function (x) { return x.getDescription() === mark; })[0]
          || cal.createEvent(b.title, from, to, {description: mark});
      }
      ids[b.n] = ev.getId();
    });
  } finally {
    lock.releaseLock();
  }
  var zone = Session.getScriptTimeZone(), day = function (d) { return Utilities.formatDate(d, zone, 'yyyy-MM-dd'); };
  return {
    ids: ids,
    events: cal.getEvents(new Date(q.from), new Date(q.to)).map(function (ev) {
      var by = (ev.getCreators()[0] || '').toLowerCase(), mine = by === me, all = ev.isAllDayEvent();
      return {
        id: ev.getId(), mine: mine, by: by, all: all,
        title: mine ? ev.getTitle() : '',        // имена чужих клиентов боту не нужны
        start: all ? day(ev.getAllDayStartDate()) : ev.getStartTime().getTime(),
        end: all ? day(ev.getAllDayEndDate()) : ev.getEndTime().getTime()
      };
    })
  };
}
