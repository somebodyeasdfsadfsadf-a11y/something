import datetime as dt
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import automat  # noqa: E402

T0 = dt.datetime(2027, 1, 10, 12, 0)


class FakeGui:
    def __init__(self, ws="spaky"):
        self.ws = ws

    def load_cfg(self):
        return {"weekly_song": self.ws}

    def job_steps(self, akcia, piesen=""):
        return akcia, [(f"{akcia} {piesen}".strip(), ["x"], False)]


class AutomatTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.stav, self.lock = self.d / "s.json", self.d / "a.lock"

    def test_due_after_interval(self):
        st = {"metriky": {"posledny_ok": (T0 - dt.timedelta(hours=25)).isoformat()}}
        self.assertTrue(automat.na_rade("metriky", st, T0))
        st["metriky"]["posledny_ok"] = (T0 - dt.timedelta(hours=5)).isoformat()
        self.assertFalse(automat.na_rade("metriky", st, T0))
        self.assertTrue(automat.na_rade("metriky", {"metriky": {"posledny_ok": (T0 - dt.timedelta(hours=13)).isoformat()}}, T0, cast=0.5))

    def test_never_enabled_is_not_due(self):
        self.assertFalse(automat.na_rade("tyzden", {}, T0))  # dobehnutie nesmie hneď vyrobiť dávku
        st = {"tyzden": {"zapnute": (T0 - dt.timedelta(days=8)).isoformat()}}
        self.assertTrue(automat.na_rade("tyzden", st, T0))

    def test_record(self):
        automat.zaznamenaj("buffer", "ok", now=T0, f=self.stav)
        st = automat.zaznamenaj("buffer", "chyba", "Buffer kľúč chýba", now=T0 + dt.timedelta(hours=6), f=self.stav)
        self.assertEqual(st["buffer"]["vysledok"], "chyba")
        self.assertEqual(st["buffer"]["posledny_ok"], T0.isoformat(timespec="minutes"))

    def test_lock(self):
        self.assertTrue(automat.zamkni("Metriky", self.lock))
        self.assertFalse(automat.zamkni("Buffer", self.lock))
        self.assertEqual(automat.zamok_drzi(self.lock), "Metriky")
        old = time.time() - (automat.ZAMOK_MAX_H + 1) * 3600
        os.utime(self.lock, (old, old))
        self.assertTrue(automat.zamkni("Buffer", self.lock))  # spadnutý beh neblokuje navždy
        automat.odomkni(self.lock)
        self.assertEqual(automat.zamok_drzi(self.lock), "")

    def test_steps(self):
        _, st = automat.kroky("buffer", FakeGui())
        self.assertEqual([s[0] for s in st][0], "zverejni spaky")
        self.assertEqual(st[-1][0], "buffer")
        self.assertEqual(len(st), 4)
        self.assertTrue(all(x[2] for x in st[:3]))  # príprava, zrušenie a náhrady sú nepovinné
        self.assertEqual(automat.kroky("tyzden", FakeGui())[1][0][0], "tyzden spaky")
        self.assertEqual(len(automat.kroky("buffer", FakeGui(ws=""))[1]), 1)

    def test_register_script(self):
        s = automat.registruj_skript("buffer", Path("C:/x/pythonw.exe"))
        self.assertIn("-StartWhenAvailable", s)
        self.assertEqual(s.count("New-ScheduledTaskTrigger -Daily"), 4)
        self.assertIn("spusti buffer", s)
        self.assertIn("-LogonType Interactive", s)
        w = automat.registruj_skript("tyzden", Path("C:/x/pythonw.exe"))
        self.assertIn("-Weekly -DaysOfWeek Sunday -At '09:00'", w)
        self.assertIn("-AtLogOn", automat.registruj_skript("dobehni", Path("C:/x/pythonw.exe")))


if __name__ == "__main__":
    unittest.main()


class LinuxTest(unittest.TestCase):
    def test_cas_a_dennik(self):
        self.assertEqual(automat._cas("Tue 2026-12-15 20:00:00 CET"), "2026-12-15T20:00")
        self.assertEqual(automat._cas("n/a"), "")
        rows = [{"cas": "2026-12-14T05:31", "udalost": "Automatika: Metriky", "detail": "", "vysledok": "ok"},
                {"cas": "2026-12-15T05:30", "udalost": "Metriky", "detail": "x", "vysledok": "chyba"}]
        self.assertEqual(automat.posledny_z_dennika("metriky", rows)["vysledok"], "chyba")
        self.assertEqual(automat.posledny_z_dennika("model", rows), {})

    def test_prehlad_na_linuxe(self):
        from unittest import mock

        def fake(*a, **kw):
            unit = next((x for x in a if x.startswith("lavide-")), "")
            if a[0] == "show":
                if "tyzden" in unit:
                    return subprocess_result(0, "LoadState=not-found\n")
                return subprocess_result(0, "LoadState=loaded\nActiveState=active\nNextElapseUSecRealtime=Wed 2026-12-16 05:30:00 CET\n"
                                            "LastTriggerUSec=Tue 2026-12-15 05:30:00 CET\n")
            return subprocess_result(0, "")

        def subprocess_result(rc, out):
            import subprocess
            return subprocess.CompletedProcess([], rc, out, "")

        with mock.patch.object(automat, "linux", lambda: True), mock.patch.object(automat, "sctl", fake), \
                mock.patch.object(automat, "citaj_stav", lambda f=None: {}):
            p = automat.prehlad()
            by = {u["id"]: u for u in p["ulohy"]}
            self.assertTrue(p["linux"])
            self.assertTrue(by["metriky"]["zapnuta"])
            self.assertEqual(by["metriky"]["dalsi"], "2026-12-16T05:30")
            self.assertTrue(by["buffer"]["bez_casovaca"])
            self.assertIn("nie je nainštalovaný", by["tyzden"]["chyba_casovaca"])
            self.assertEqual(automat.zapni(["buffer"]), [])  # buffer nemá časovač
