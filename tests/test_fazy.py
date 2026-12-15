import copy
import csv
import datetime as dt
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
import fazy as F  # noqa: E402

TODAY = dt.date(2027, 1, 20)
HN = {"SP-L1": ["introvert", "sk_cz_hudba"], "SP-L2": ["piatok_vecer", "muzikanti"], "SP-L3": ["rano_po", "silvester"],
      "SP-L4": ["introvert"], "SP-L5": ["situationship"], "SP-L6": ["piatok_vecer"],
      "ST-L1": ["muzikanti"], "ST-L2": ["introvert", "zly_den"]}


def hooks():
    return [{"lyric_ref": k, "piesen": "Špaky", "uryvok_text": "x", "vaha": "1.0"} for k in
            ("SP-L1", "SP-L2", "SP-L3", "SP-L4", "SP-L5", "SP-L6")] + [
        {"lyric_ref": k, "piesen": "Stavy", "uryvok_text": "y", "vaha": "1.0"} for k in ("ST-L1", "ST-L2")]


def videos(spec):
    """spec: zoznam (počet, rate, {stĺpec: hodnota}) -> log, metrics."""
    log, met, i = [], [], 0
    for n, rate, cols in spec:
        for _ in range(n):
            vid = f"v{i}"
            i += 1
            log.append({"datum": "2027-01-01", "video_id": vid, **cols})
            for lab, val in (("Views", 1000), ("Shares", rate / 2), ("Saves", rate / 2)):
                met.append({"stiahnute": "2027-01-15", "video_id": vid, "platforma": "tiktok", "metrika": lab, "hodnota": val})
    return log, met


def start_videos(n_each=6, good="SP-L1"):
    spec = []
    for h in ("SP-L1", "SP-L3", "SP-L5"):
        for k, (cs, ts, sv, zb, ni) in enumerate([("vyzva", "N2_SK", "veta-vers", "archive", "introvert"),
                                                  ("priznanie", "N1_SKCZ", "len-vers", "stock", "rano_po"),
                                                  ("vyzva", "N1_SKCZ", "karaoke-jemne", "archive", "situationship")]):
            cnt = n_each // 3 + (1 if k < n_each % 3 else 0)
            spec.append((cnt, 30 if h == good else 5, {"hook_id": h, "caption_styl": cs, "tag_set": ts, "styl": sv,
                                                         "zdroj_zaberu": zb, "nika": ni}))
    return videos(spec)


def rows(state, dim, stav=None):
    return [r["id"] for r in state if r["dim"] == dim and (stav is None or r["stav"] == stav)]


class Fazy(unittest.TestCase):
    def test_phase_table(self):
        self.assertEqual(F.phase(0)[:2], (1, 0.0))
        self.assertEqual(F.phase(15)[:2], (2, 0.15))
        self.assertEqual(F.phase(200)[:2], (4, 0.33))

    def test_start_without_data_adds_nothing(self):
        st = F.default_state()
        before = copy.deepcopy(st)
        notes, rep = F.step(st, hooks(), [], [], TODAY, HN, "Špaky")
        self.assertEqual([r["stav"] for r in st], [r["stav"] for r in before])
        self.assertEqual(rep["faza"], 1)
        self.assertEqual(set(rows(st, "hacik", "aktivne")), {"SP-L1", "SP-L3", "SP-L5"})
        self.assertGreaterEqual(len(rows(st, "styl_videa", "aktivne")), 3)  # obraz: viac presetov naraz
        self.assertEqual(set(rows(st, "zaber", "aktivne")), {"archive", "stock"})

    def test_expands_with_mutation_of_leader(self):
        st = F.default_state()
        log, met = start_videos(6, good="SP-L1")
        notes, rep = F.step(st, hooks(), log, met, TODAY, HN, "Špaky", {"styl_videa": {"veta-vers", "len-vers",
                                                                                      "karaoke-jemne", "len-veta"}})
        self.assertEqual(rep["faza"], 2)
        self.assertIn("SP-L2", rows(st, "hacik", "aktivne"))  # rodic = SP-L1 = líder
        self.assertIn("SP-L6", rows(st, "hacik", "caka"))     # len 1 nové rameno na krok
        self.assertIn("piatok_vecer", rows(st, "nika", "aktivne"))  # nika nového háčika (dosiahnuteľná)
        self.assertIn("len-veta", rows(st, "styl_videa", "aktivne"))
        self.assertNotIn("A-dennik", rows(st, "styl_videa", "aktivne"))  # nie je v config render.styles
        # vyzývateľ blokuje ďalšie rozšírenie, kým nemá MIN_N videí
        notes2, _ = F.step(st, hooks(), log, met, TODAY, HN, "Špaky")
        self.assertEqual(rows(st, "hacik", "aktivne").count("SP-L6"), 0)
        self.assertTrue(any("SP-L2" in d["why"] for d in _["dims"] if d["dim"] == "hacik"))

    def test_too_few_videos_per_arm_blocks(self):
        st = F.default_state()
        log, met = start_videos(6)
        log2 = [r for r in log if r["hook_id"] != "SP-L5"] + [r for r in log if r["hook_id"] == "SP-L5"][:3]
        F.step(st, hooks(), log2, met, TODAY, HN, "Špaky")
        self.assertEqual(set(rows(st, "hacik", "aktivne")), {"SP-L1", "SP-L3", "SP-L5"})

    def test_full_set_retires_only_clear_loser(self):
        st = F.default_state()
        for r in st:
            if r["dim"] == "hacik" and r["id"] == "SP-L2":
                r["stav"] = "aktivne"
        spec = [(10, 30, {"hook_id": "SP-L1"}), (10, 20, {"hook_id": "SP-L3"}), (10, 25, {"hook_id": "SP-L5"}),
                (10, 1, {"hook_id": "SP-L2"})]
        log, met = videos(spec)
        notes, _ = F.step(st, hooks(), log, met, TODAY, HN, "Špaky")
        self.assertIn("SP-L2", rows(st, "hacik", "vyradene"))
        self.assertEqual(len(rows(st, "hacik", "aktivne")), 4)
        # rovnaké výsledky -> nikto nie je jasne horší -> čaká sa
        st = F.default_state()
        for r in st:
            if r["dim"] == "hacik" and r["id"] == "SP-L2":
                r["stav"] = "aktivne"
        spec = [(10, 30 if i % 2 else 2, {"hook_id": h}) for h in ("SP-L1", "SP-L2", "SP-L3", "SP-L5") for i in range(2)]
        log, met = videos(spec)
        _n, rep = F.step(st, hooks(), log, met, TODAY, HN, "Špaky")
        self.assertEqual(rows(st, "hacik", "vyradene"), [])
        self.assertTrue(any("čaká sa na dáta" in d["why"] for d in rep["dims"] if d["dim"] == "hacik"))

    def test_allocate_challenger_share(self):
        w = F.allocate(["a", "b", "c"], {"a": 2.0, "b": 1.0, "c": 0}, ["c"], 0.15)
        self.assertAlmostEqual(sum(w.values()), 3)
        self.assertAlmostEqual(w["c"] / 3, 0.15)
        self.assertAlmostEqual(w["a"], 2 * w["b"])
        self.assertEqual(F.allocate(["a", "b"], {"a": 1.3, "b": 0.7}, [], 0.25), {"a": 1.3, "b": 0.7})

    def test_new_song_init_and_tied_niche(self):
        st = [r for r in F.default_state() if r["dim"] != "nika"]
        st += [{"dim": "nika", "skupina": "", "id": "introvert", "stav": "aktivne", "rodic": "", "start": "1", "od": "", "poznamka": ""}]
        notes, _ = F.step(st, hooks(), [], [], TODAY, HN, "Stavy")
        self.assertEqual(set(rows(st, "hacik", "aktivne")) & {"ST-L1", "ST-L2"}, {"ST-L1", "ST-L2"})
        self.assertIn("muzikanti", rows(st, "nika", "aktivne"))  # ST-L1 nemal aktívnu niku
        self.assertNotIn("zly_den", rows(st, "nika", "aktivne"))  # ST-L2 už má introvert

    def test_dropped_by_lavide_is_retired(self):
        st = F.default_state()
        hk = hooks()
        hk[2]["vaha"] = "0"  # SP-L3 vyradil lavide.recompute_weights
        F.step(st, hk, [], [], TODAY, HN, "Špaky")
        self.assertIn("SP-L3", rows(st, "hacik", "vyradene"))


class FazyFiles(unittest.TestCase):
    """Celý beh nad kópiou strategy/: váhy v súboroch + filter v lavide.py a generátore."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        s = Path(self.tmp.name)
        self.old = {k: getattr(F, k) for k in ("STATE", "HOOKS", "LOG", "METRICS", "STYLY", "SADY", "HNIKY", "REPORT")}
        for k, v in self.old.items():
            if v.exists():
                shutil.copy(v, s / v.name)
            setattr(F, k, s / v.name)

    def tearDown(self):
        for k, v in self.old.items():
            setattr(F, k, v)
        self.tmp.cleanup()

    def test_run_writes_weights_and_report(self):
        F.STATE.unlink(missing_ok=True)
        F.run(today=TODAY, song="Špaky")
        w = {r["lyric_ref"]: r["vaha"] for r in F.read(F.HOOKS)}
        self.assertEqual(w["SP-L2"], "0")
        self.assertEqual(w["SP-L4"], "0")
        self.assertGreater(float(w["SP-L1"]), 0)
        self.assertEqual(w["ST-L2"], "1.0")  # iná pieseň sa nemení (ST-L1 je vypnutý: text o kapele)
        self.assertEqual({r["id"]: r["vaha"] for r in F.read(F.STYLY)}["kratke"], "0")
        self.assertTrue(F.REPORT.read_text(encoding="utf-8").startswith("# Fázy modelu"))
        self.assertEqual(F.active("nika", F.read(F.STATE)), {"introvert", "rano_po", "situationship"})

    def test_lavide_filters_niches(self):
        import lavide
        F.run(today=TODAY, song="Špaky")
        cfg = {"paths": {"log_csv": str(F.LOG), "captions_csv": str(ROOT / "strategy" / "captions.csv")},
               "band": {"mesto": "Bratislava"}}
        from unittest import mock
        with mock.patch.object(lavide, "song_meta", lambda cfg, song: {"title": "Špaky"}):
            caps = lavide.load_captions(cfg, "Špaky", {"hook_id": "SP-L3",
                                        "uryvok_text": "Mám nárok na vrátenie / No tak mám nárok na vrátenie tejto noci?"})
        self.assertTrue(caps)
        self.assertEqual({c["niche"] for c in caps}, {"rano_po"})  # silvester ešte nie je v hre, texty o kapele (muzikanti) sú zakázané
        self.assertEqual(lavide.fazy_aktivne(cfg, "styl_videa"), {"rytmus-4", "rytmus-6"})  # 2026-12-15: len strih do rytmu


if __name__ == "__main__":
    unittest.main()
