import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lavide  # noqa: E402

UCTY = [{"nazov": "noc", "siet": "tiktok", "niky": ["piatok_vecer"]},
        {"nazov": "vnutro", "siet": "tiktok", "niky": ["introvert"]},
        {"nazov": "hudba", "siet": "tiktok", "niky": ["muzikanti"]}]


def cfg(**sc):
    base = {"timezone": "Europe/Bratislava", "times": ["17:30", "20:30"], "per_day": 2}
    base.update(sc)
    return {"paths": {}, "schedule": base, "publish": {"buffer": {"ucty": UCTY}}}


def vids(niche, n):
    return [{"video_id": f"{niche}{i}", "caption_row": {"niche": niche, "slot": "weekday_late"}} for i in range(n)]


START = dt.date(2027, 1, 4)
PER_ACC = dict(na_ucet_denne=3, casy_uctov=["08:30", "17:30", "20:00"], posun_uctov_min=15)


class PerAccountScheduleTest(unittest.TestCase):
    def test_three_a_day_on_each_account(self):
        order = vids("piatok_vecer", 6) + vids("introvert", 6) + vids("muzikanti", 6)
        out = lavide.assign_times(cfg(**PER_ACC), order, START, set())
        days = {}
        for v, w in zip(order, out):
            days.setdefault((w.date(), v["caption_row"]["niche"]), []).append(w.strftime("%H:%M"))
        self.assertEqual(days[(START, "piatok_vecer")], ["08:30", "17:30", "20:00"])
        self.assertEqual(days[(START, "introvert")], ["08:45", "17:45", "20:15"])
        self.assertEqual(days[(START, "muzikanti")], ["09:00", "18:00", "20:30"])
        self.assertEqual(len(days), 6)  # 2 dni x 3 účty
        self.assertEqual(len({w.isoformat() for w in out}), 18)

    def test_taken_counts_per_account(self):
        c = cfg(**PER_ACC)
        t = {f"{START}T{h}:00+01:00": "piatok_vecer" for h in ("08:30", "17:30", "20:00")}
        out = lavide.assign_times(c, vids("piatok_vecer", 1) + vids("introvert", 1), START, set(t), t)
        self.assertEqual(out[0].date(), START + dt.timedelta(days=1))
        self.assertEqual(out[1].date(), START)

    def test_niche_less_goes_to_least_busy_account(self):
        c = cfg(**PER_ACC)
        t = {f"{START}T{h}:00+01:00": "piatok_vecer" for h in ("08:30", "17:30")}
        t[f"{START}T09:00:00+01:00"] = ""  # bez niky, podľa posunu je to účet hudba
        out = lavide.assign_times(c, vids("", 2), START, set(t), t)
        self.assertEqual([w.strftime("%H:%M") for w in out], ["08:45", "17:45"])  # vnutro má v ten deň najmenej

    def test_old_mode_unchanged(self):
        out = lavide.assign_times(cfg(), vids("introvert", 5), START, set())
        self.assertEqual([w.date() for w in out], [START] * 2 + [START + dt.timedelta(days=1)] * 2 + [START + dt.timedelta(days=2)])

    def test_weekly_count(self):
        self.assertEqual(lavide.weekly_count(cfg(**PER_ACC), "x"), 63)


if __name__ == "__main__":
    unittest.main()


class PlanPerAccountTest(unittest.TestCase):
    def test_equal_videos_per_account_with_own_niches(self):
        c = cfg(**PER_ACC)
        c["seasonal"] = {}
        rows = {"a": ("introvert", "x1"), "b": ("introvert", "x2"), "c": ("piatok_vecer", "y1"), "d": ("muzikanti", "z1"),
                "e": ("politika", "bad")}
        hook = {"hook_id": "H", "vaha": 1.0, "uryvok_text": "u", "start": 0, "end": 1}
        texts = {"H": [(t, {"niche": n}) for n, t in rows.values()]}
        _, by_niche = lavide.tiktok_accounts(c)
        accs = ["noc", "vnutro", "hudba"]
        out = lavide.plan_variants_ucty(c, "s", [hook], texts, accs, by_niche, 9, {"stock": [Path("a.mp4"), Path("b.mp4")]},
                                        ["stock"], {"stock": 0}, {}, [{"name": "d"}], {"title": "T"})
        per = {}
        for v in out:
            per[by_niche[v["caption_row"]["niche"]]] = per.get(by_niche[v["caption_row"]["niche"]], 0) + 1
        self.assertEqual(per, {"noc": 3, "vnutro": 3, "hudba": 3})
        self.assertNotIn("bad", {v["overlay"] for v in out})


class RozbehTest(unittest.TestCase):
    RB = {"zaciatok": "2027-01-04", "rozbeh_dni": 7, "start_spolu": 4, "po_rozbehu_na_ucet": 2, "krok_dni": 2}

    def c(self):
        return cfg(**PER_ACC, rozbeh=self.RB)

    def denne(self, d):
        return [lavide.limit_uctu(self.c(), START + dt.timedelta(days=d), a, 3, START) for a in range(3)]

    def test_prvy_tyzden_4_spolu_a_ucet_s_dvoma_sa_striedaju(self):
        for d in range(7):
            self.assertEqual(sum(self.denne(d)), 4)
            self.assertTrue(all(1 <= x <= 2 for x in self.denne(d)))
        self.assertEqual({self.denne(d).index(2) for d in range(3)}, {0, 1, 2})

    def test_potom_rast_o_jedno_na_ucet_kazde_2_dni_do_9(self):
        spolu = [sum(self.denne(d)) for d in range(7, 14)]
        self.assertEqual(spolu, [6, 6, 9, 9, 9, 9, 9])

    def test_rozvrh_dodrzi_limity(self):
        order = vids("piatok_vecer", 9) + vids("introvert", 9) + vids("muzikanti", 9)
        out = lavide.assign_times(self.c(), order, START, set())
        per = {}
        for v, w in zip(order, out):
            per[(w.date(), v["caption_row"]["niche"])] = per.get((w.date(), v["caption_row"]["niche"]), 0) + 1
        for d in range(6):  # 27 videí = 6 plných dní po 4
            day = START + dt.timedelta(days=d)
            self.assertEqual(sum(n for (x, _), n in per.items() if x == day), 4, day)

    def test_tyzdenna_davka_v_rozbehu_a_bez_neho(self):
        c = self.c()
        c["schedule"]["rozbeh"] = {**self.RB, "zaciatok": dt.date.today().isoformat()}
        self.assertEqual(lavide.weekly_count(c, "x"), 28)
        self.assertEqual(lavide.weekly_count(cfg(**PER_ACC), "x"), 63)


class JitterTest(unittest.TestCase):
    def test_jitter_is_bounded_deterministic_and_distinct(self):
        order = vids("piatok_vecer", 6) + vids("introvert", 6)
        c = cfg(**PER_ACC, jitter_min=5)
        a = lavide.assign_times(c, order, START, set())
        b = lavide.assign_times(c, order, START, set())
        self.assertEqual(a, b)
        base = lavide.assign_times(cfg(**PER_ACC), order, START, set())
        diffs = [abs((x - y).total_seconds()) / 60 for x, y in zip(a, base)]
        self.assertTrue(all(d <= 5 for d in diffs))
        self.assertTrue(any(d > 0 for d in diffs))
        self.assertEqual(len({t.isoformat() for t in a}), len(a))
