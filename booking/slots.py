"""Правила свободного времени. Все времена в минутах от 00:00.

Правила согласованы с Вадимом 23.12.2026, полное описание в README.md.
"""
WINDOW = 90        # единственное допустимое окно между клиентами
GRID = 30          # шаг для первой записи в пустом дне
NEAR_DAYS = 3      # дни 0-3: место под окрашивание не бережём
MID_DAYS = 6       # дни 4-6: бережём 3 часа, дальше 6 часов
MID_RESERVE = 180
FAR_RESERVE = 360


def free_intervals(start, end, busy):
    out, cur = [], start
    for s, e in sorted(busy):
        if s > cur:
            out.append((cur, min(s, end)))
        cur = max(cur, e)
        if cur >= end:
            break
    if cur < end:
        out.append((cur, end))
    return [(a, b) for a, b in out if b > a]


def _longest(start, end, busy):
    return max((b - a for a, b in free_intervals(start, end, busy)), default=0)


def _keeps_reserve(day, svc, days_ahead, start):
    """Останется ли место под окрашивание, если поставить услугу на start."""
    if days_ahead <= NEAR_DAYS:
        return True
    if days_ahead <= MID_DAYS:
        need = MID_RESERVE
        taken = svc["kind"] == "color" or any(b["kind"] == "color" for b in day["bookings"])
    else:
        need = FAR_RESERVE
        taken = svc["complex"] or any(b["complex"] for b in day["bookings"])
    if taken:
        return True
    busy = [(b["start"], b["end"]) for b in day["bookings"]] + list(day["blocks"])
    if _longest(day["start"], day["color_end"], busy) < need:
        return True     # день уже не вмещает окрашивание, отдаём его под остальное
    return _longest(day["start"], day["color_end"], busy + [(start, start + svc["dur"])]) >= need


def offers(day, svc, days_ahead, not_before=0):
    """Список (start, вид). Вид: tight вплотную, gap через окно 1:30, free свободный выбор.

    day: start, end, color_end, bookings [{start,end,kind,complex}], blocks [(s,e)]
    svc: dur, kind (cut|color), complex
    not_before: самое раннее время сегодня.
    """
    dur = svc["dur"]
    limit = day["color_end"] if svc["kind"] == "color" else day["end"]
    bookings = sorted(day["bookings"], key=lambda b: b["start"])
    blocks = sorted(day["blocks"])
    busy = [(b["start"], b["end"]) for b in bookings] + blocks
    free = free_intervals(day["start"], max(day["end"], day["color_end"]), busy)
    found = {}

    def add(s, how, a, b):
        if s < a or s + dur > min(b, limit) or s < not_before:
            return
        if not _keeps_reserve(day, svc, days_ahead, s):
            return
        if found.get(s) != "tight":
            found[s] = how

    if not bookings:
        for a, b in free:
            s = -(-max(a, not_before) // GRID) * GRID
            if a >= not_before:
                add(a, "free", a, b)
            while s + dur <= min(b, limit):
                add(s, "free", a, b)
                s += GRID
        return sorted(found.items())

    starts = {b["start"] for b in bookings}
    ends = {b["end"] for b in bookings}
    # Одно открытое окно за раз: пока оно не занято, второе не создаём.
    has_window = any(y["start"] - x["end"] >= WINDOW
                     and not any(s < y["start"] and e > x["end"] for s, e in blocks)
                     for x, y in zip(bookings, bookings[1:]))
    for a, b in free:
        left, right = a in ends, b in starts
        # Закрытый промежуток между клиентом и свободным временем считаем «вплотную».
        near_left = left or any(e <= a for e in ends)
        near_right = right or any(s >= b for s in starts)
        if near_left:
            add(a, "tight", a, b)
            if a < not_before:   # вплотную уже поздно: ближайшее возможное время сегодня
                add(-(-not_before // GRID) * GRID, "free", a, b)
        if near_right and not (near_left and a >= not_before and 0 < b - dur - a < GRID):
            add(b - dur, "tight", a, b)
        if has_window:
            continue
        if left:
            s = a + WINDOW
            rest = b - s - dur
            if not right or rest == 0 or rest >= WINDOW:
                add(s, "gap", a, b)
        if right:
            s = b - WINDOW - dur
            rest = s - a
            if not left or rest == 0 or rest >= WINDOW:
                add(s, "gap", a, b)
    return sorted(found.items())
