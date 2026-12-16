import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import aktualizacia  # noqa: E402

ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def g(cwd, *a):
    r = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, env=ENV)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def zapis(d: Path, meno: str, text: str):
    (d / meno).parent.mkdir(parents=True, exist_ok=True)
    (d / meno).write_text(text, encoding="utf-8")


def commit(d: Path, subory: dict, msg="c"):
    for k, v in subory.items():
        zapis(d, k, v)
    g(d, "add", "-A")
    g(d, "commit", "-q", "-m", msg)
    return g(d, "rev-parse", "HEAD")


@unittest.skipUnless(shutil.which("git"), "git chýba")
class TestAktualizacia(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.origin = self.tmp / "origin.git"
        g(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.dev = self.tmp / "dev"   # „cloud“: sem pribúdajú PR do main
        g(self.tmp, "clone", "-q", str(self.origin), str(self.dev))
        g(self.dev, "checkout", "-q", "-b", "main")
        commit(self.dev, {"gui.py": "v1\n", "config.yaml": "a: 1\nb: 2\n", "strategy/d.csv": "x\n", ".gitignore": "output/\n.env\n"})
        g(self.dev, "push", "-q", "origin", "main")
        self.pc = self.tmp / "pc"
        g(self.tmp, "clone", "-q", str(self.origin), str(self.pc))
        for k, v in (("user.name", "pc"), ("user.email", "pc@pc")):
            g(self.pc, "config", k, v)
        zapis(self.pc, ".env", "TAJNE=1\n")
        zapis(self.pc, "output/video.mp4", "video")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def novy_main(self, subory=None):
        h = commit(self.dev, subory or {"gui.py": "v2\n"})
        g(self.dev, "push", "-q", "origin", "main")
        return h

    def chranene_ostali(self):
        self.assertEqual((self.pc / ".env").read_text(), "TAJNE=1\n")
        self.assertEqual((self.pc / "output/video.mp4").read_text(), "video")

    def test_fast_forward_a_stav(self):
        h = self.novy_main()
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "aktualizovane")
        self.assertEqual(g(self.pc, "rev-parse", "HEAD"), h)
        self.assertIn("gui.py", r["zmenene"])
        self.assertTrue(r["posledna_kontrola"])
        self.assertEqual(aktualizacia.citaj_stav(self.pc)["vysledok"], "aktualizovane")
        self.chranene_ostali()
        self.assertEqual(aktualizacia.aktualizuj(self.pc)["vysledok"], "aktualne")

    def test_lokalne_zmeny_ostanu(self):
        self.novy_main({"gui.py": "v2\n", "config.yaml": "a: 1\nb: 2\nc: 3\n"})
        zapis(self.pc, "config.yaml", "a: 9\nb: 2\n")   # panel zmenil nastavenie, iný riadok než nová verzia
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "aktualizovane", r)
        self.assertEqual((self.pc / "config.yaml").read_text(), "a: 9\nb: 2\nc: 3\n")
        self.assertEqual(g(self.pc, "stash", "list"), "")

    def test_konflikt_nic_neprepise(self):
        stary = g(self.pc, "rev-parse", "HEAD")
        self.novy_main({"config.yaml": "a: 2\nb: 2\n"})
        zapis(self.pc, "config.yaml", "a: 7\nb: 2\n")
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "zablokovane")
        self.assertEqual(g(self.pc, "rev-parse", "HEAD"), stary)
        self.assertEqual((self.pc / "config.yaml").read_text(), "a: 7\nb: 2\n")
        self.assertEqual(g(self.pc, "stash", "list"), "")
        self.chranene_ostali()

    def test_nesledovany_subor_sa_neprepise(self):
        stary = g(self.pc, "rev-parse", "HEAD")
        self.novy_main({"novy.py": "z main\n"})
        zapis(self.pc, "novy.py", "moj\n")
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "zablokovane")
        self.assertEqual((self.pc / "novy.py").read_text(), "moj\n")
        self.assertEqual(g(self.pc, "rev-parse", "HEAD"), stary)

    def test_ina_vetva_sa_prepne_na_main(self):
        g(self.pc, "checkout", "-q", "-b", "claude/vzorka")
        data = commit(self.pc, {"strategy/d.csv": "x\ny\n"}, "Ovládací panel: dáta")
        g(self.pc, "push", "-q", "origin", "claude/vzorka")
        g(self.dev, "fetch", "-q", "origin")   # PR: vetva PC zlúčená do main a k tomu nový kód
        g(self.dev, "merge", "-q", "--no-edit", "origin/claude/vzorka")
        h = self.novy_main()
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "aktualizovane", r)
        self.assertEqual(r["vetva"], "main")
        self.assertEqual(g(self.pc, "rev-parse", "HEAD"), h)
        self.assertEqual(g(self.pc, "rev-parse", "--abbrev-ref", "main@{upstream}"), "origin/main")
        self.assertEqual(g(self.pc, "rev-parse", "claude/vzorka"), data)   # stará vetva ostala nedotknutá

    def test_data_panela_sa_prelozia_na_main(self):
        g(self.pc, "checkout", "-q", "-b", "claude/vzorka")
        commit(self.pc, {"strategy/d.csv": "x\nnove\n"}, "Ovládací panel: dáta")
        h = self.novy_main({"gui.py": "v3\n"})
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "aktualizovane", r)
        self.assertEqual(r["vetva"], "main")
        self.assertTrue(aktualizacia._je_predok(self.pc, h, "HEAD"))
        self.assertEqual((self.pc / "strategy/d.csv").read_text(), "x\nnove\n")
        self.assertEqual((self.pc / "gui.py").read_text(), "v3\n")
        self.assertEqual(g(self.origin, "rev-parse", "main"), g(self.pc, "rev-parse", "HEAD"))   # dáta odoslané do main

    def test_vlastny_kod_na_pc_sa_neprepise(self):
        moj = commit(self.pc, {"gui.py": "moja oprava\n"}, "oprava na PC")
        self.novy_main({"stav.py": "nove\n"})
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "zablokovane")
        self.assertEqual(g(self.pc, "rev-parse", "HEAD"), moj)
        self.assertEqual((self.pc / "gui.py").read_text(), "moja oprava\n")

    def test_konflikt_dat_sa_vrati(self):
        commit(self.pc, {"strategy/d.csv": "pc\n"}, "Ovládací panel: dáta")
        moj = g(self.pc, "rev-parse", "HEAD")
        self.novy_main({"strategy/d.csv": "cloud\n"})
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "zablokovane")
        self.assertEqual(g(self.pc, "rev-parse", "HEAD"), moj)
        self.assertEqual(aktualizacia._rozrobene(self.pc), "")

    def test_treba_restart(self):
        aktualizacia.zapamataj(self.pc)
        self.novy_main({"strategy/d.csv": "len data\n"})
        aktualizacia.aktualizuj(self.pc)
        self.assertEqual(aktualizacia.treba_restart(self.pc), [])
        self.novy_main({"gui.py": "v9\n", "requirements.txt": "x\n"})
        aktualizacia.aktualizuj(self.pc)
        self.assertEqual(sorted(aktualizacia.treba_restart(self.pc)), ["gui.py", "requirements.txt"])
        self.assertTrue(aktualizacia.zmenene_od_startu(self.pc, "requirements.txt"))

    def test_bez_internetu(self):
        g(self.pc, "remote", "set-url", "origin", str(self.tmp / "neexistuje.git"))
        r = aktualizacia.aktualizuj(self.pc)
        self.assertEqual(r["vysledok"], "chyba")
        self.assertTrue(r["posledna_kontrola"])

    def test_bez_gitu(self):
        d = self.tmp / "prazdny"
        d.mkdir()
        self.assertEqual(aktualizacia.aktualizuj(d)["vysledok"], "bez_git")


if __name__ == "__main__":
    unittest.main()
