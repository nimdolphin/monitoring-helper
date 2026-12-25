import itertools, random, unittest
from slots import offers

def t(s): h, m = s.split(":"); return int(h) * 60 + int(m)
def f(m): return f"{m//60}:{m%60:02d}"
CUT = dict(dur=90, kind="cut", complex=False)
MEN = dict(dur=75, kind="cut", complex=False)
FRINGE = dict(dur=30, kind="cut", complex=False)
ROOTS = dict(dur=135, kind="color", complex=False)
TONE = dict(dur=150, kind="color", complex=False)
CONT = dict(dur=270, kind="color", complex=False)
BIG = dict(dur=360, kind="color", complex=True)
BIGCUT = dict(dur=420, kind="color", complex=True)
ALL = [CUT, MEN, FRINGE, ROOTS, TONE, CONT, BIG, BIGCUT]
def bk(s, svc): return dict(start=t(s), end=t(s) + svc["dur"], kind=svc["kind"], complex=svc["complex"])
def day(*b, blocks=()): return dict(start=660, end=1260, color_end=1320, bookings=list(b), blocks=[(t(a), t(c)) for a, c in blocks])
def got(*a, **k): return [f(s) for s, _ in offers(*a, **k)]

class Rules(unittest.TestCase):
    def test_vadim_example_cut(self):
        r = dict(offers(day(bk("12:00", CUT)), CUT, 1))
        self.assertEqual(r, {t("13:30"): "tight", t("15:00"): "gap"})
    def test_vadim_example_chain(self):
        d = day(bk("12:00", CUT))
        self.assertIn("13:30", got(d, BIG, 1))
        d["bookings"].append(bk("13:30", BIG))
        self.assertIn("19:30", got(d, ROOTS, 1))
        self.assertEqual(got(d, CUT, 1), ["19:30"])
    def test_empty_near_any_time(self):
        r = got(day(), CUT, 3)
        self.assertEqual((r[0], r[-1], len(r)), ("11:00", "19:30", 18))
        self.assertIn("15:00", r)
    def test_limits(self):
        self.assertEqual(got(day(), BIG, 9)[-1], "16:00")
        self.assertEqual(got(day(), BIGCUT, 9)[-1], "15:00")
        self.assertEqual(got(day(), MEN, 1)[-1], "19:30")
    def test_far_keeps_six_hours(self):
        r = got(day(), CUT, 7)
        self.assertNotIn("15:00", r); self.assertIn("11:00", r); self.assertIn("19:30", r)
        self.assertIn("15:00", got(day(), CUT, 6))
    def test_far_open_after_big(self):
        self.assertEqual(got(day(bk("11:00", BIG)), CUT, 10), ["17:00", "18:30"])
    def test_day_without_six_hours_is_open(self):
        self.assertIn("16:30", got(day(bk("15:00", CUT)), CUT, 8))
    def test_mid_keeps_three(self):
        d = day(blocks=[("16:00", "22:00")])   # свободно 11-16
        self.assertEqual(got(d, CUT, 5), ["11:00", "11:30", "14:00", "14:30"])
        self.assertIn("12:30", got(d, CUT, 3))
    def test_one_window_only(self):
        d = day(bk("12:00", CUT), bk("15:00", CUT))
        self.assertEqual(got(d, CUT, 1), ["13:30", "16:30"])
        self.assertEqual(got(d, MEN, 1), ["13:30", "16:30"])
    def test_today(self):
        d = day(bk("12:00", CUT))
        self.assertEqual(got(d, CUT, 0, not_before=t("16:10")), ["16:30"])
        self.assertEqual(got(day(), CUT, 0, not_before=t("16:10"))[0], "16:30")
        self.assertEqual(got(day(), CUT, 0, not_before=t("20:30")), [])
    def test_blocks(self):
        d = day(bk("11:00", CUT), blocks=[("12:30", "14:00")])
        self.assertEqual(got(d, CUT, 1), ["14:00"])
    def test_window_and_closing(self):
        self.assertEqual(got(day(bk("18:00", CUT)), CUT, 2), ["15:00", "16:30", "19:30"])
    def test_random_days_invariants(self):
        rnd = random.Random(1)
        for _ in range(4000):
            n = rnd.randint(0, 12); d = day()
            if rnd.random() < .4:
                s = rnd.randrange(660, 1200, 30); d["blocks"].append((s, s + rnd.choice([60, 90, 180])))
            for _ in range(8):
                sv = rnd.choice(ALL); o = offers(d, sv, n)
                if not o: continue
                s, how = rnd.choice(o); e = s + sv["dur"]
                self.assertGreaterEqual(s, 660)
                self.assertLessEqual(e, 1320 if sv["kind"] == "color" else 1260)
                for a, b in [(x["start"], x["end"]) for x in d["bookings"]] + d["blocks"]:
                    self.assertTrue(e <= a or s >= b)
                if d["bookings"] and not d["blocks"]:
                    gaps = [abs(s - x["end"]) for x in d["bookings"]] + [abs(x["start"] - e) for x in d["bookings"]]
                    self.assertTrue(0 in gaps or 90 in gaps)
                d["bookings"].append(dict(start=s, end=e, kind=sv["kind"], complex=sv["complex"]))
if __name__ == "__main__": unittest.main()
