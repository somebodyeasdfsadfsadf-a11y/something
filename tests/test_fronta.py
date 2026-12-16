import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import automat  # noqa: E402
import fronta  # noqa: E402
import gui  # noqa: E402


class TestDbZamok(unittest.TestCase):
    def test_vnoreny_a_uvolneny(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "db.lock"
            with fronta.db_zamok("a", subor=f):
                with fronta.db_zamok("b", subor=f):
                    pass
                self.assertEqual(fronta._stav["hlbka"], 1)
            self.assertEqual(fronta._stav["hlbka"], 0)
            self.assertIsNone(fronta._stav["fh"])

    def test_druhy_proces_caka(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "db.lock"
            kod = ("import sys; sys.path.insert(0, sys.argv[1]); import fronta; from pathlib import Path\n"
                   "fronta.zamkni('dieta', timeout=1.5, subor=Path(sys.argv[2])); print('ZISKAL')")
            with fronta.db_zamok("rodic", subor=f):
                r = subprocess.run([sys.executable, "-c", kod, str(ROOT), str(f)], capture_output=True, text=True)
                self.assertNotIn("ZISKAL", r.stdout)
                self.assertIn("TimeoutError", r.stderr)
            r = subprocess.run([sys.executable, "-c", kod, str(ROOT), str(f)], capture_output=True, text=True)
            self.assertIn("ZISKAL", r.stdout)


class FrontaZaklad(unittest.TestCase):
    def setUp(self):
        gui.QUEUE.clear()
        for k in ("dovod_konca", "znova", "skupina"):
            gui.JOB.pop(k, None)
        gui.JOB.update(bezi=False, fronta=[])
        gui.JOB_B.update(bezi=False)
        self.tmp = tempfile.TemporaryDirectory()
        self.spustene = []
        self.p = [mock.patch.object(gui, "job_steps", lambda a, p="": (f"Úloha {a}", [("krok", ["x"], False)])),
                  mock.patch.object(gui.automat, "zamkni", lambda n: True),
                  mock.patch.object(gui, "FRONTA_NASTAVENIE", Path(self.tmp.name) / "n.json"),
                  mock.patch.object(gui.threading, "Thread", lambda target, args, daemon: mock.Mock(start=lambda: self.spustene.append(args[2])))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()
        gui.QUEUE.clear()
        gui.JOB.pop("dovod_konca", None)
        gui.JOB.update(bezi=False, fronta=[])
        gui.JOB_B.update(bezi=False)


class TestFronta(FrontaZaklad):
    def test_predvolene_poradie(self):
        self.assertLess(gui.prio_skupiny("buffer"), gui.prio_skupiny("stahovanie"))
        self.assertLess(gui.prio_skupiny("render"), gui.prio_skupiny("stahovanie"))
        self.assertLess(gui.prio_skupiny("nahrady"), gui.prio_skupiny("stahovanie"))
        self.assertEqual(gui.job_skupina("auto_buffer"), "buffer")
        self.assertEqual(gui.job_skupina("git"), "ostatne")

    def test_druha_uloha_sa_zaradi_namiesto_odmietnutia(self):
        self.assertEqual(gui.start_job("zabery"), (True, "Úloha zabery"))
        self.assertTrue(gui.JOB["bezi"])
        ok, msg = gui.start_job("nahrad", "pesnicka")
        self.assertTrue(ok)
        self.assertTrue(msg.startswith("Zaradené do fronty (1.)"))

    def test_poradie_podla_priority_a_dedup(self):
        gui.start_job("zabery")                      # beží
        gui.start_job("git")
        gui.start_job("zabery", "x")
        gui.start_job("buffer")
        gui.start_job("nahrad", "s")
        self.assertEqual([f["akcia"] for f in gui.JOB["fronta"]], ["buffer", "nahrad", "git", "zabery"])
        gui.start_job("nahrad", "s")
        self.assertEqual(len(gui.QUEUE), 4)

    def test_zmena_priority_plati_aj_pre_cakajuce(self):
        gui.JOB.update(bezi=True, skupina="ostatne")
        gui.start_job("buffer")
        gui.start_job("nahrad", "s")
        self.assertEqual(gui.JOB["fronta"][0]["akcia"], "buffer")
        gui.fronta_akcia({"akcia": "poradie", "poradie": ["nahrady"]})
        self.assertEqual([f["akcia"] for f in gui.JOB["fronta"]], ["nahrad", "buffer"])
        self.assertEqual(gui.fronta_nastavenie()["poradie"][0], "nahrady")   # uložené
        gui.fronta_akcia({"akcia": "predvolene"})
        self.assertEqual(gui.JOB["fronta"][0]["akcia"], "buffer")

    def test_dalsia_sa_spusti_po_dobehnuti(self):
        gui.start_job("zabery")
        gui.start_job("git")
        gui.start_job("nahrad", "s")
        gui.JOB["bezi"] = False
        gui.pump()
        self.assertEqual(gui.JOB["akcia"], "nahrad")
        self.assertEqual(self.spustene, ["zabery", "nahrad"])

    def test_automatika_drzi_zamok_uloha_pocka(self):
        with mock.patch.object(gui.automat, "zamkni", lambda n: False):
            ok, msg = gui.start_job("nahrad", "s")
            self.assertTrue(msg.startswith("Zaradené"))
            self.assertFalse(gui.JOB["bezi"])
        gui.pump()
        self.assertTrue(gui.JOB["bezi"])

    def test_vyssia_priorita_prerusi_stahovanie(self):
        gui.start_job("zabery")
        self.assertTrue(gui.JOB["pauzovatelna"])
        with mock.patch.object(gui, "_koniec") as k:
            gui.start_job("nahrad", "s")
        self.assertEqual(gui.JOB["dovod_konca"], "prerusene")
        k.assert_called_once()

    def test_lahka_uloha_bezi_suzbezne_so_stahovanim(self):
        gui.start_job("zabery")
        with mock.patch.object(gui, "_koniec") as k:
            ok, msg = gui.start_job("buffer")
        k.assert_not_called()
        self.assertTrue(gui.JOB_B["bezi"])
        self.assertEqual(msg, "Úloha buffer")
        self.assertEqual(self.spustene, ["zabery", "buffer"])
        ok, msg = gui.start_job("nahrad", "s")       # náhrada (ffmpeg) sa so sťahovaním (CLIP) neprekrýva
        self.assertTrue(msg.startswith("Zaradené"))
        self.assertEqual(gui.JOB["dovod_konca"], "prerusene")

    def test_tazke_ulohy_nebezia_naraz(self):
        gui.start_job("tyzden")
        gui.start_job("nahrad", "s")
        self.assertFalse(gui.JOB_B["bezi"])
        self.assertEqual(len(gui.QUEUE), 1)

    def test_nizsia_uloha_nepreruší(self):
        gui.fronta_akcia({"akcia": "poradie", "poradie": ["stahovanie"]})   # používateľ dal sťahovaniu prednosť
        gui.start_job("zabery")
        with mock.patch.object(gui, "_koniec") as k:
            gui.start_job("buffer")
        k.assert_not_called()
        self.assertNotIn("dovod_konca", gui.JOB)

    def test_pozastav_a_obnov_cakajucu(self):
        gui.start_job("git")
        gui.start_job("buffer")
        i = gui.JOB["fronta"][0]["id"]
        gui.fronta_akcia({"akcia": "pozastav", "id": i})
        gui.JOB["bezi"] = False
        gui.pump()
        self.assertNotEqual(gui.JOB["akcia"], "buffer")
        gui.fronta_akcia({"akcia": "zrus", "id": i})
        self.assertFalse([q for q in gui.QUEUE if q["akcia"] == "buffer"])

    def test_pozastav_beziacu_len_pauzovatelnu(self):
        gui.start_job("git")
        self.assertFalse(gui.fronta_akcia({"akcia": "pozastav_beziacu"})["ok"])
        gui.JOB.update(bezi=False)
        gui.start_job("zabery")
        with mock.patch.object(gui, "_koniec"):
            self.assertTrue(gui.fronta_akcia({"akcia": "pozastav_beziacu"})["ok"])
        self.assertEqual(gui.JOB["dovod_konca"], "pozastavene")

    def test_stav_ukazuje_poradie(self):
        import stav
        gui.start_job("zabery")
        gui.start_job("nahrad", "s")
        with tempfile.TemporaryDirectory() as d:
            r = stav.prehlad({}, gui.JOB, root=Path(d), bd=Path(d))
        self.assertEqual(r["fronta"][0]["akcia"], "nahrad")


class TestBehPodprocesu(FrontaZaklad):
    """Skutočné podprocesy: časový limit, zrušenie, obnova prerušeného sťahovania."""

    def setUp(self):
        super().setUp()
        for x in self.p[-1:]:
            x.stop()          # skutočné vlákna
        self.p.pop()
        self.p.append(mock.patch.object(gui, "dennik", mock.Mock()))
        self.p[-1].start()
        gui.JOB.update(bezi=True, riadky=[], skupina="ostatne")

    def spi(self):
        return [("spí", [sys.executable, "-c", "import time; time.sleep(60)"], False)]

    def test_casovy_limit_ukonci_zasekntu_ulohu(self):
        with mock.patch.object(gui, "job_limit_s", lambda a: 1):
            t0 = time.time()
            gui._run("Zaseknutá", self.spi(), "git")
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(gui.JOB["vysledok"], "chyba")
        self.assertIn("Prekročený čas", gui.JOB["sprava"])

    def test_zrusenie_bezacej(self):
        vlakno = threading.Thread(target=gui._run, args=("Dlhá", self.spi(), "git"))
        vlakno.start()
        time.sleep(1)
        gui._koniec("zrusene")
        vlakno.join(15)
        self.assertFalse(vlakno.is_alive())
        self.assertEqual(gui.JOB["vysledok"], "prerusene")
        self.assertIn("zrušená", gui.JOB["sprava"])

    def test_prerusene_stahovanie_sa_vrati_do_fronty(self):
        q = {"seq": 7, "akcia": "zabery", "piesen": "", "nazov": "Sťahovanie", "steps": self.spi(), "skupina": "stahovanie"}
        gui.JOB.update(skupina="stahovanie", bezi=True)
        with mock.patch.object(gui.automat, "odomkni"), mock.patch.object(gui, "_pump_locked"):
            vlakno = threading.Thread(target=gui._run_locked, args=("Sťahovanie", q["steps"], "zabery", q))
            vlakno.start()
            time.sleep(1)
            gui.JOB["dovod_konca"] = "prerusene"
            gui._koniec("prerusene")
            vlakno.join(15)
        self.assertEqual([x["seq"] for x in gui.QUEUE], [7])
        self.assertFalse(gui.QUEUE[0]["pozastavena"])


class TestDatabaza(unittest.TestCase):
    def test_wal_a_opakovanie_zapisu(self):
        import sqlite3
        import zabery
        with tempfile.TemporaryDirectory() as d:
            con = zabery.connect(Path(d) / "k.sqlite")
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            volania = []

            def zapis():
                volania.append(1)
                if len(volania) < 3:
                    raise sqlite3.OperationalError("database is locked")
                return "ok"
            with mock.patch.object(fronta.time, "sleep", lambda s: None):
                self.assertEqual(fronta.s_opakovanim(zapis, con), "ok")
            self.assertEqual(len(volania), 3)
            with self.assertRaises(sqlite3.OperationalError):   # iná chyba sa neopakuje
                fronta.s_opakovanim(lambda: (_ for _ in ()).throw(sqlite3.OperationalError("no such table: x")), con)
            con.close()


class TestZasekntyZamok(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "automat.lock"

    def tearDown(self):
        automat.odomkni(self.f)
        self.tmp.cleanup()

    def test_mrtvy_proces_uvolni_zamok(self):
        self.f.write_text("999999|%d|Náhrada za NIE" % int(time.time()), encoding="utf-8")
        with mock.patch("beh.pid_zije", lambda pid: False):
            self.assertEqual(automat.zamok_drzi(self.f), "")
            self.assertTrue(automat.zamkni("Buffer", self.f))

    def test_starý_zamok_bez_tepu_je_mrtvy(self):   # presne chyba zo screenshotu: starý formát, nikto ho neobnovuje
        self.f.write_text("Náhrada za NIE", encoding="utf-8")
        old = time.time() - 3600
        os.utime(self.f, (old, old))
        self.assertTrue(automat.zamok_info(self.f)["mrtvy"])
        self.assertEqual(automat.zamok_drzi(self.f), "")
        self.assertTrue(automat.zamkni("Buffer", self.f))

    def test_zivy_zamok_s_tepom_drzi(self):
        self.assertTrue(automat.zamkni("Render", self.f))
        i = automat.zamok_info(self.f)
        self.assertEqual((i["nazov"], i["pid"], i["mrtvy"]), ("Render", os.getpid(), False))
        self.assertFalse(automat.zamkni("Buffer", self.f))
        self.assertEqual(automat.zamok_drzi(self.f), "Render")

    def test_tep_obnovuje_zamok(self):
        with mock.patch.object(automat, "TEP_KROK_S", 0.1):
            self.assertTrue(automat.zamkni("Render", self.f))
            old = time.time() - 120
            os.utime(self.f, (old, old))
            time.sleep(0.6)
        self.assertLess(automat.zamok_info(self.f)["tep_s"], 60)

    def test_uvolnenie_zabudnuteho_zamku_v_panele(self):
        self.f.write_text("%d|%d|Náhrada za NIE" % (os.getpid(), int(time.time())), encoding="utf-8")
        gui.QUEUE.clear()
        with mock.patch.object(automat, "ZAMOK", self.f), mock.patch.object(gui, "JOB_LOCK", threading.Lock()), \
                mock.patch.object(gui.threading, "Thread", lambda target, args, daemon: mock.Mock(start=lambda: None)), \
                mock.patch.object(gui, "job_steps", lambda a, p="": ("Buffer", [])):
            gui.JOB.update(bezi=False, skupina="")
            gui.JOB_B.update(bezi=False)
            gui.start_job("buffer")           # zámok drží náš vlastný zabudnutý záznam, nesmie sa zaseknúť
            self.assertTrue(gui.JOB["bezi"])
        gui.JOB["bezi"] = False
        gui.QUEUE.clear()


if __name__ == "__main__":
    unittest.main()
