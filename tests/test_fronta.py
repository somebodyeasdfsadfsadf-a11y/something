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


class TestFronta(unittest.TestCase):
    def setUp(self):
        gui.QUEUE.clear()
        gui.JOB.update(bezi=False, fronta=[])
        self.spustene = []
        self.p = [mock.patch.object(gui, "job_steps", lambda a, p="": (f"Úloha {a}", [("krok", ["x"], False)])),
                  mock.patch.object(gui.automat, "zamkni", lambda n: True),
                  mock.patch.object(gui.threading, "Thread", lambda target, args, daemon: mock.Mock(start=lambda: self.spustene.append(args[2])))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        gui.QUEUE.clear()
        gui.JOB.update(bezi=False, fronta=[])

    def test_priorita(self):
        self.assertLess(gui.job_prio("nahrad"), gui.job_prio("git"))
        self.assertLess(gui.job_prio("zamietni"), gui.job_prio("zabery"))
        self.assertEqual(gui.job_prio("tyzden"), gui.PRIO_VYSOKA)

    def test_druha_uloha_sa_zaradi_namiesto_odmietnutia(self):
        self.assertEqual(gui.start_job("zabery"), (True, "Úloha zabery"))
        self.assertTrue(gui.JOB["bezi"])
        ok, msg = gui.start_job("nahrad", "pesnicka")
        self.assertTrue(ok)
        self.assertTrue(msg.startswith("Zaradené do fronty (1.)"))
        self.assertEqual([f["akcia"] for f in gui.JOB["fronta"]], ["nahrad"])

    def test_poradie_podla_priority_a_dedup(self):
        gui.start_job("zabery")                      # beží
        gui.start_job("buffer")                      # bežná
        gui.start_job("zabery", "x")                 # nízka
        ok, msg = gui.start_job("nahrad", "s")       # vysoká: ide pred ostatné
        self.assertIn("(1.)", msg)
        self.assertEqual([f["akcia"] for f in gui.JOB["fronta"]], ["nahrad", "buffer", "zabery"])
        gui.start_job("nahrad", "s")                 # rovnaká úloha sa nezaradí dvakrát
        self.assertEqual(len(gui.QUEUE), 3)

    def test_dalsia_sa_spusti_po_dobehnuti(self):
        gui.start_job("zabery")
        gui.start_job("buffer")
        gui.start_job("nahrad", "s")
        gui.JOB["bezi"] = False
        gui.pump()
        self.assertEqual(gui.JOB["akcia"], "nahrad")
        self.assertEqual(self.spustene, ["zabery", "nahrad"])
        self.assertEqual([f["akcia"] for f in gui.JOB["fronta"]], ["buffer"])

    def test_automatika_drzi_zamok_uloha_pocka(self):
        with mock.patch.object(gui.automat, "zamkni", lambda n: False):
            ok, msg = gui.start_job("nahrad", "s")
            self.assertTrue(msg.startswith("Zaradené"))
            self.assertFalse(gui.JOB["bezi"])
        gui.pump()
        self.assertTrue(gui.JOB["bezi"])

    def test_nizka_priorita_procesu(self):
        self.assertEqual(gui.nizka_priorita(gui.PRIO_BEZNA), {})
        self.assertTrue(gui.nizka_priorita(gui.PRIO_NIZKA))

    def test_stav_ukazuje_poradie(self):
        import stav
        gui.start_job("zabery")
        gui.start_job("nahrad", "s")
        with tempfile.TemporaryDirectory() as d:
            r = stav.prehlad({}, gui.JOB, root=Path(d), bd=Path(d))
        self.assertEqual(r["fronta"][0]["akcia"], "nahrad")


if __name__ == "__main__":
    unittest.main()
