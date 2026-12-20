import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gui  # noqa: E402
import lavide  # noqa: E402


def plan(n=10):
    out = []
    for i in range(n):
        out.append({"video_id": f"v{i}", "hook_id": f"h{i % 3}", "ucet": f"u{i % 2}", "caption_row": {"niche": f"n{i % 4}"},
                    "clip": f"c{i}.mp4", "overlay": f"t{i}"})
    return out


class TestVyberVzorky(unittest.TestCase):
    def test_rozne_ucty_a_temy(self):
        v = lavide.vyber_vzorku(plan(), 4)
        self.assertEqual(len(v), 4)
        self.assertEqual({x["ucet"] for x in v}, {"u0", "u1"})
        self.assertEqual(len({x["caption_row"]["niche"] for x in v}), 4)

    def test_viac_ako_je(self):
        self.assertEqual(len(lavide.vyber_vzorku(plan(3), 10)), 3)

    def test_zachova_poradie_planu(self):
        ids = [x["video_id"] for x in lavide.vyber_vzorku(plan(), 4)]
        self.assertEqual(ids, sorted(ids, key=lambda i: int(i[1:])))


class TestRenderVzorkaAZvysok(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.cfg = {"paths": {"output": str(d / "output")}, "_dir": d, "render": {}}
        self.rendered = []
        self.reg = []

        def fake_render(cfg, al, v, audio, out, preview=False):
            out.write_bytes(b"x")
            self.rendered.append(v["video_id"])

        self.p = [mock.patch.object(lavide, "song_dir", lambda c, s: d), mock.patch.object(lavide, "load_aligned", lambda c, s: {}),
                  mock.patch.object(lavide, "find_audio", lambda x: d / "a.mp3"),
                  mock.patch.object(lavide, "plan_variants", lambda *a, **k: plan(8)),
                  mock.patch.object(lavide, "next_batch_id", lambda c, t: "R05"),
                  mock.patch.object(lavide, "phase_cfg", lambda c: c),
                  mock.patch.object(lavide, "render_one", fake_render),
                  mock.patch.object(lavide, "register_batch", lambda *a: self.reg.append(a)),
                  mock.patch.object(lavide, "p", lambda cfg, k: Path(cfg["paths"][k])),
                  mock.patch.dict(sys.modules, {"zabery": mock.Mock(auto_vstup=mock.Mock(side_effect=AssertionError("render nesmie importovať")),
                                                                       apply_to_variants=lambda c, v, record=True: v)})]
        (d / "build").mkdir()
        (d / "build" / "hooks.json").write_text(json.dumps([{"hook_id": "h0"}]), encoding="utf-8")
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_vzorka_renderuje_len_cast_a_zvysok_sa_dorenderuje(self):
        v = lavide.cmd_render(self.cfg, "pies", 8, typ="release", vzorka=3)
        self.assertEqual(len(v), 3)
        self.assertEqual(len(self.rendered), 3)
        out = Path(self.cfg["paths"]["output"]) / "pies"
        self.assertEqual(len(json.loads((out / "variants.json").read_text(encoding="utf-8"))), 3)
        zv = json.loads((out / "plan-R05.json").read_text(encoding="utf-8"))
        self.assertEqual(len(zv), 5)
        self.assertEqual(lavide.najdi_plan_zvysku(self.cfg, "pies"), "R05")
        self.assertEqual(len(self.reg), 1)
        # zvyšok
        v2 = lavide.cmd_render(self.cfg, "pies", typ="release", pokracuj="R05")
        self.assertEqual(len(v2), 8)
        self.assertEqual(len(self.rendered), 8)
        self.assertEqual(len(set(self.rendered)), 8)   # nič sa nerenderovalo dvakrát
        self.assertFalse((out / "plan-R05.json").exists())
        self.assertEqual(len(json.loads((out / "variants.json").read_text(encoding="utf-8"))), 8)
        self.assertEqual(len(self.reg), 1)             # dávka sa nezapisuje druhýkrát
        self.assertEqual(lavide.najdi_plan_zvysku(self.cfg, "pies"), "")


class TestPanelVzorka(unittest.TestCase):
    def test_kroky_uloh(self):
        n, st = gui.job_steps("vzorka", "pies|6")
        self.assertEqual(n, "Skúšobné videá")
        cmd = next(c for _, c, _ in st if "vzorka" in c)
        self.assertEqual(cmd[-4:], ["--piesen", "pies", "-n", "6"])
        self.assertEqual(next(c for _, c, _ in gui.job_steps("vzorka", "pies|999")[1] if "vzorka" in c)[-1], "20")
        with self.assertRaises(ValueError):
            gui.job_steps("vzorka", "../x|4")
        self.assertIn("dorenderuj", next(c for _, c, _ in gui.job_steps("dorenderuj", "pies")[1] if "dorenderuj" in c))

    def test_patri_do_skupiny_render(self):
        self.assertEqual(gui.job_skupina("vzorka"), "render")
        self.assertEqual(gui.job_skupina("dorenderuj"), "render")

    def test_stav_dorenderovania_caka_na_ano(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "output" / "pies"
            d.mkdir(parents=True)
            cfg = {"paths": {"output": "output"}}
            (d / "plan-R05.json").write_text(json.dumps([{"video_id": "x"}] * 5), encoding="utf-8")
            (d / "variants-R05.json").write_text(json.dumps([{"video_id": "a"}, {"video_id": "b"}]), encoding="utf-8")
            with mock.patch.object(gui, "ROOT", Path(t)):
                s = gui.vzorka_stav(cfg, "pies")
                self.assertEqual((s["batch"], s["zostava"], s["vzoriek"], s["moze"]), ("R05", 5, 2, False))
                gui.set_approval(cfg, "pies", "a", 1)
                self.assertTrue(gui.vzorka_stav(cfg, "pies")["moze"])
                self.assertEqual(gui.vzorka_stav(cfg, "../x")["batch"], "")


if __name__ == "__main__":
    unittest.main()
