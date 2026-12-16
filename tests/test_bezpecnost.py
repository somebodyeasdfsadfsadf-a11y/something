import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bezpecnost  # noqa: E402

BAD = {
    "politika": "Fico by to nedal lepšie",
    "nabozenstvo": "modlím sa, nech je piatok",
    "nasilie": "zabijem ho, ak to povie",
    "sex": "noc s ním a ráno nič",
    "drogy_alkohol": "opitá v piatok o tretej",
    "urazky": "si kokot, ak nesúhlasíš",
    "osoby_a_znacky": "@niekto toto si zaslúži",
    "ragebait": "všetky ženy sú rovnaké",
    "zdravie_a_pravo": "toto ti vylieči depresiu",
    "vymyslene_tvrdenia": "napísal som to po koncerte v Prahe",
    "clickbait_a_vyhrazky": "neuveríš, čo sa stalo ďalej",
}
GOOD = ["v piatok sa tvárim, že som extrovert", "sociálna batéria 3 %", "poznáš to? Špaky",
        "bola to len jedna noc, hej?", "#slovenskahudba #akustickypop #lavide", "notifikácia z fotiek, 9:41"]


class BezpecnostTest(unittest.TestCase):
    def test_each_category_blocks(self):
        for kat, text in BAD.items():
            with self.subTest(kat=kat):
                self.assertIn(kat, [p["kategoria"] for p in bezpecnost.skontroluj(text)])

    def test_safe_texts_pass(self):
        for t in GOOD:
            with self.subTest(t=t):
                self.assertEqual(bezpecnost.skontroluj(t), [])

    def test_niches(self):
        self.assertEqual(bezpecnost.nika_ok("introvert"), [])
        self.assertTrue(bezpecnost.nika_ok("politika"))
        self.assertTrue(bezpecnost.nika_ok("party_drogy"))

    def test_caption_replaced_and_logged(self):
        f = Path(tempfile.mkdtemp()) / "log.csv"
        orig = bezpecnost.LOG
        bezpecnost.LOG = f
        try:
            out = bezpecnost.oprav_popis({}, {"video_id": "v1", "title": "Špaky"}, "neuveríš! Špaky #lavide")
            bezpecnost.oprav_popis({}, {"video_id": "v1", "title": "Špaky"}, "neuveríš! Špaky #lavide")
        finally:
            bezpecnost.LOG = orig
        self.assertTrue(bezpecnost.ok(out))
        self.assertIn("Špaky", out)
        self.assertEqual(len(bezpecnost.citaj_log(f)), 1)  # rovnaké zamietnutie sa zapíše len raz

    def test_filter_texts_drops_unsafe_and_bad_niche(self):
        kept = bezpecnost.filtruj_texty("H", [("ok text", {"niche": "introvert"}), ("neuveríš", None),
                                              ("ok iný", {"niche": "politika"})], log=False)
        self.assertEqual([t for t, _ in kept], ["ok text"])

    def test_true_facts_whitelist(self):
        pr = dict(bezpecnost.pravidla())
        pr["pravdive_fakty"] = [bezpecnost.norm("napísal som to o sebe")]
        self.assertEqual(bezpecnost.skontroluj("napísal som to o sebe na párty", pr), [])

    def test_band_claims_always_rejected(self):
        pr = bezpecnost.pravidla()
        self.assertEqual(pr["pravdive_fakty"], [])  # rozhodnutie 2026-12-15: nikdy nepovoliť
        for t in ["napísal som to o sebe", "sme 4 z Bratislavy", "nahrali sme to naživo", "bez autotune",
                  "chalani povedali, že to nikto nebude počúvať", "naša pieseň", "štyria študenti z Bratislavy",
                  "bicie, klavír, akustika, basa"]:
            self.assertTrue(bezpecnost.skontroluj(t, pr), t)
        for t in ["sociálna batéria 3 % a ešte sme len prišli", "komu by si to poslal?", "poznáš to? Špaky"]:
            self.assertEqual(bezpecnost.skontroluj(t, pr), [], t)

    def test_config_default_captions_have_no_band_claims(self):
        import yaml
        pr = bezpecnost.pravidla()
        cfg = yaml.safe_load(open(Path(__file__).resolve().parent.parent / "config.yaml", encoding="utf-8"))
        for t in cfg["captions"]:
            self.assertEqual(bezpecnost.skontroluj(t.format(title="Špaky", uryvok="x"), pr), [], t)
            self.assertNotIn("link v bio", t)

    def test_shipped_texts_have_no_band_claims(self):
        import csv
        pr = bezpecnost.pravidla()
        root = Path(__file__).resolve().parent.parent / "strategy"
        for f, cols in (("captions.csv", ("on_screen_text", "caption")), ("caption-sablony.csv", ("text",))):
            for r in csv.DictReader(open(root / f, encoding="utf-8")):
                for c in cols:
                    self.assertEqual(bezpecnost.skontroluj(r[c], pr), [], r[c])


if __name__ == "__main__":
    unittest.main()


class KnizniceTextov(unittest.TestCase):
    """Celá knižnica zdrojových textov musí prejsť filtrom. Ak test padne, oprav ZDROJ (captions.csv, šablóny,
    hooky.csv, song.yaml, bezpecne_popisy), nie filter: filter je len záloha a jeho zásah sa zapisuje ako chyba."""

    def test_no_source_text_is_caught(self):
        import yaml
        root = Path(__file__).resolve().parent.parent
        cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
        zle = bezpecnost.kontrola_projektu(cfg)
        self.assertEqual(zle, [], "\n".join(f"{x['kde']} {x['id']}: {x['text']}" for x in zle))

    def test_hit_writes_error_to_diary(self):
        import dennik
        d = Path(tempfile.mkdtemp())
        o = (bezpecnost.LOG, bezpecnost._LOG_PREDVOLENY, dennik.SUBOR, dennik.REPORT)
        bezpecnost.LOG = bezpecnost._LOG_PREDVOLENY = d / "b.csv"
        dennik.SUBOR, dennik.REPORT = d / "d.csv", d / "r.md"
        try:
            pr = bezpecnost.pravidla()
            bezpecnost.zapis("popis", "v1", "sme 4 z Bratislavy", bezpecnost.skontroluj("sme 4 z Bratislavy", pr), "x")
            rows = dennik.citaj(d / "d.csv")
            self.assertEqual(rows[0]["vysledok"], "chyba")
        finally:
            bezpecnost.LOG, bezpecnost._LOG_PREDVOLENY, dennik.SUBOR, dennik.REPORT = o


class DuplicityTest(unittest.TestCase):
    def test_captions_csv_has_no_cross_account_duplicates(self):
        import yaml
        root = Path(__file__).resolve().parent.parent
        cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(bezpecnost.duplicity(cfg, historia=False), [])

    def test_detects_same_text_on_two_accounts(self):
        d = Path(tempfile.mkdtemp())
        (d / "strategy").mkdir()
        (d / "strategy" / "captions.csv").write_text(
            "niche,caption,on_screen_text\na,toto je rovnaky popis #x,\nb,Toto je rovnaký popis #y,\n", encoding="utf-8")
        cfg = {"publish": {"buffer": {"ucty": [{"nazov": "u1", "niky": ["a"]}, {"nazov": "u2", "niky": ["b"]}]}}}
        o = bezpecnost.ROOT
        bezpecnost.ROOT = d
        try:
            r = bezpecnost.duplicity(cfg)
        finally:
            bezpecnost.ROOT = o
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["ucty"], ["u1", "u2"])

    def test_safe_caption_varies_by_video(self):
        cfg = {}
        a = {bezpecnost.oprav_popis(cfg, {"video_id": f"v{i}", "title": "X"}, "sme 4 z Bratislavy", 0) for i in range(12)}
        self.assertGreater(len(a), 3)


class KontrolaPravidielTest(unittest.TestCase):
    def test_anglictina_a_dlzka(self):
        self.assertTrue(bezpecnost._je_anglicky("you and the night"))
        self.assertFalse(bezpecnost._je_anglicky("poznáš to? Špaky"))

    def test_vsetky_pravidla_su_vypisane(self):
        import lavide
        r = bezpecnost.kontrola_pravidiel(lavide.load_config(Path(bezpecnost.ROOT / "config.yaml")))
        self.assertEqual([p["id"] for p in r["pravidla"]], ["slova", "duplicity", "dlzka", "jazyk", "spodok"])
        self.assertEqual(r["ok"], not r["nepresli"])
        self.assertTrue(all(x["dovody"] for x in r["nepresli"]))

    def test_gui_audit_pocita_texty_do_odznaku(self):
        import gui
        from unittest import mock
        ok = {"pravidla": [], "nepresli": [], "ok": True}
        zle = {"pravidla": [], "nepresli": [{"kde": "x", "id": "1", "text": "t", "dovody": ["d"]}], "ok": False}
        with mock.patch.object(gui.bezpecnost, "kontrola_pravidiel", return_value=ok):
            a = gui.audit_stav({})
        with mock.patch.object(gui.bezpecnost, "kontrola_pravidiel", return_value=zle):
            b = gui.audit_stav({})
        self.assertEqual(b["odznak"], a["odznak"] + 1)
        self.assertFalse(b["stav_ok"])
