import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import dosah as D  # noqa: E402
import fazy as F  # noqa: E402

CFG = {"publish": {"buffer": {"ucty": [
    {"nazov": "tt-vnutro", "siet": "tiktok", "niky": ["introvert", "rano_po"]},
    {"nazov": "tt-noc", "siet": "tiktok", "niky": ["situationship"]}]}}}


def make(views, nika="introvert", start=1, snap="2027-02-20", extra=None, prefix="v"):
    """views: zoznam zhliadnutí po dňoch od 2027-01-{start}; vráti (log, metrics)."""
    log, met = [], []
    for i, v in enumerate(views):
        vid = f"{prefix}{i}"
        d = dt.date(2027, 1, start) + dt.timedelta(days=i)
        log.append({"datum": f"{d}T20:30:00+01:00", "platforma": "tiktok", "video_id": vid, "nika": nika,
                    "hook_id": "SP-L1", **(extra(i) if extra else {})})
        for lab, val in (("views", v), ("shares", v * 0.02), ("likes", v * 0.05)):
            met.append({"stiahnute": snap, "video_id": vid, "platforma": "tiktok", "metrika": lab, "hodnota": str(val)})
    return log, met


class Dosah(unittest.TestCase):
    def test_single_zero_is_suspicion_not_account(self):
        log, met = make([800, 900, 700, 1000, 850, 900, 5, 950])
        res = D.analyze(log, met, CFG)
        st = {v["video_id"]: v["stav"] for v in res["videa"]}
        self.assertEqual(st["v6"], "podozrenie")
        self.assertEqual(st["v7"], "ok")
        self.assertEqual(res["ucty"]["tt-vnutro"]["stav"], "podozrenie")
        self.assertEqual(D.noisy(res["videa"]), {"v6"})

    def test_run_of_three_is_account_suppression(self):
        log, met = make([800, 900, 700, 1000, 850, 3, 0, 12])
        res = D.analyze(log, met, CFG)
        self.assertEqual({v["video_id"] for v in res["videa"] if v["stav"] == "zasumene"}, {"v5", "v6", "v7"})
        self.assertEqual(res["ucty"]["tt-vnutro"]["stav"], "potlacenie")
        self.assertIn("pauzu", D.ODPORUCANIE["potlacenie"])

    def test_relative_floor_uses_account_baseline(self):
        # 150 zhliadnutí je pri základe ~5000 podozrivé, pri základe ~300 normálne
        log, met = make([5000, 5200, 4800, 5100, 4900, 150])
        self.assertEqual(D.analyze(log, met, CFG)["videa"][-1]["stav"], "podozrenie")
        log, met = make([300, 320, 280, 310, 290, 150])
        self.assertEqual(D.analyze(log, met, CFG)["videa"][-1]["stav"], "ok")

    def test_accounts_are_separate_and_young_videos_wait(self):
        l1, m1 = make([800, 900, 700, 1000, 850, 3, 0, 12], nika="introvert")
        l2, m2 = make([400, 500, 450, 420], nika="situationship", prefix="n")
        l3, m3 = make([0], nika="situationship", start=20, snap="2027-01-20", prefix="y")  # zverejnené v deň snímky
        res = D.analyze(l1 + l2 + l3, m1 + m2 + m3, CFG)
        self.assertEqual(res["ucty"]["tt-vnutro"]["stav"], "potlacenie")
        self.assertEqual(res["ucty"]["tt-noc"]["stav"], "ok")
        self.assertEqual(next(v for v in res["videa"] if v["video_id"] == "y0")["stav"], "mlade")
        self.assertTrue(any(w["ucet"] == "tt-noc" for w in res["tyzdne"]))

    def test_content_suspect_arm(self):
        # preset X má 4 z 5 videí ~0, ostatné nie -> skôr obsah
        views = [800, 0, 900, 0, 850, 2, 950, 1, 800, 900, 870, 0]
        log, met = make(views, extra=lambda i: {"styl": "X" if views[i] < 20 or i == 0 else "Y"})
        sus = D.content_suspects(D.classify(D.videos(log, met, D.accounts_by_niche(CFG))))
        self.assertTrue(any(c["dim"] == "styl" and c["rameno"] == "X" for c in sus))


TODAY = dt.date(2027, 3, 1)
HOOKS = [{"lyric_ref": k, "piesen": "Špaky", "uryvok_text": "x", "vaha": "1.0"} for k in
         ("SP-L1", "SP-L2", "SP-L3", "SP-L4", "SP-L5", "SP-L6")]
HN = {"SP-L1": ["introvert"], "SP-L2": ["piatok_vecer"], "SP-L3": ["rano_po"], "SP-L4": ["introvert"],
      "SP-L5": ["situationship"], "SP-L6": ["piatok_vecer"]}


def bandit_videos(spec):
    log, met, i = [], [], 0
    for hook, rates in spec.items():
        for r in rates:
            vid = f"b{i}"
            i += 1
            log.append({"datum": "2027-01-05", "video_id": vid, "hook_id": hook})
            for lab, val in (("Views", 1000), ("Shares", r)):
                met.append({"stiahnute": "2027-02-01", "video_id": vid, "platforma": "tiktok", "metrika": lab, "hodnota": val})
    return log, met


def rows(state, dim, stav):
    return [r["id"] for r in state if r["dim"] == dim and r["stav"] == stav]


class Penalizacia(unittest.TestCase):
    def test_weak_videos_penalized(self):
        st = {"A": [2, 6, 0], "B": [2, 6, 6]}  # rovnaké úspechy, B má samé slabé neúspechy
        pb = F.p_best(["A", "B"], st, seed="t")
        self.assertGreater(pb["A"], 0.7)
        self.assertLess(F.score(st["B"]), F.score(st["A"]))

    def test_repeatedly_weak_arm_retired_below_cap(self):
        state = F.default_state()
        log, met = bandit_videos({"SP-L1": [20] * 8, "SP-L3": [15, 18, 2, 20, 16, 14, 19, 17],
                                  "SP-L5": [1] * 8})
        notes, _ = F.step(state, HOOKS, log, met, TODAY, HN, "Špaky")
        self.assertIn("SP-L5", rows(state, "hacik", "vyradene"))
        self.assertTrue(any("opakovane slabé" in n for n in notes))
        # nové rameno je mutácia víťaza (SP-L2 má rodiča SP-L1), nie potomok slabého SP-L5 (SP-L6)
        self.assertIn("SP-L2", rows(state, "hacik", "aktivne"))
        self.assertIn("SP-L6", rows(state, "hacik", "caka"))

    def test_noisy_videos_do_not_count(self):
        state = F.default_state()
        log, met = bandit_videos({"SP-L1": [20] * 8, "SP-L3": [15] * 8, "SP-L5": [1] * 8})
        noisy = {r["video_id"] for r in log if r["hook_id"] == "SP-L5"}
        _n, rep = F.step(state, HOOKS, log, met, TODAY, HN, "Špaky", noisy=noisy)
        self.assertIn("SP-L5", rows(state, "hacik", "aktivne"))  # potlačený dosah nie je chyba háčika
        self.assertEqual(rep["vynechane"], 8)

    def test_content_suspect_retired(self):
        state = F.default_state()
        sus = [{"dim": "styl", "rameno": "karaoke-jemne", "podozrive": 4, "videi": 5}]
        notes, _ = F.step(state, HOOKS, [], [], TODAY, HN, "Špaky", suspects=sus)
        self.assertIn("karaoke-jemne", rows(state, "styl_videa", "vyradene"))

    def test_last_arm_never_retired(self):
        state = [{"dim": "styl_videa", "skupina": "", "id": "X", "stav": "aktivne", "rodic": "", "start": "1", "od": "",
                  "poznamka": ""}]
        F.step(state, [], [], [], TODAY, {}, "", suspects=[{"dim": "styl", "rameno": "X", "podozrive": 5, "videi": 5}])
        self.assertEqual(state[0]["stav"], "aktivne")

    def test_bandit_weights(self):
        w = F.bandit_weights(["a", "b"], {"a": 1.0, "b": 0.0}, 0.2)
        self.assertAlmostEqual(sum(w.values()), 2)
        self.assertGreaterEqual(w["b"], 0.2 - 1e-9)


class Panel(unittest.TestCase):
    def test_warning_in_panel(self):
        from unittest import mock
        sys.path.insert(0, str(ROOT))
        import gui
        fake = {"tt-noc": {"stav": "potlacenie", "podozrive_5": 3}, "tt-vnutro": {"stav": "ok", "podozrive_5": 0}}
        with mock.patch.object(gui, "dosah_ucty", lambda: fake):
            asks = gui.computed_asks(gui.load_cfg())
            vety = gui.stav_modelu()["vety"]
        a = next(x for x in asks if x["id"] == "_dosah_tt-noc")
        self.assertIn("pauzu", a["otazka"])
        self.assertFalse(any(x["id"] == "_dosah_tt-vnutro" for x in asks))
        self.assertTrue(any("tt-noc" in v for v in vety))


class ReachNeprepiseViews(unittest.TestCase):
    def test_zero_reach_after_views_keeps_views(self):
        # Buffer vracia views aj reach=0 v tej istej snímke; reach nesmie prepísať zhliadnutia
        log, met = make([800, 900, 700])
        met += [{"stiahnute": "2027-02-20", "video_id": f"v{i}", "platforma": "tiktok", "metrika": "reach",
                 "hodnota": "0.0"} for i in range(3)]
        res = D.analyze(log, met, CFG)
        self.assertEqual(sorted(v["zhliadnutia"] for v in res["videa"]), [700, 800, 900])
        self.assertTrue(all(v["stav"] != "zasumene" for v in res["videa"]))


if __name__ == "__main__":
    unittest.main()
