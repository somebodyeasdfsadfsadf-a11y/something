import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import zabery  # noqa: E402


def _klip(p: Path, w: int, h: int, farba: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={farba}:s={w}x{h}:d=2:r=25",
                    "-pix_fmt", "yuv420p", str(p)], check=True)


def _rozmer(p: Path) -> tuple[int, int]:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout.strip().split(",")
    return int(r[0]), int(r[1])


class Montaz16(unittest.TestCase):
    def test_vojst_zostane_16_9_a_zvisly_zdroj_dostane_pruhy(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            a, b, out = d / "a.mp4", d / "b.mp4", d / "m.mp4"
            _klip(a, 1280, 720, "gray")
            _klip(b, 540, 960, "blue")  # zvislý zdroj
            self.assertTrue(zabery.montage([(a, 1.0), (b, 1.0)], out, 1920, 1080, vojst=True))
            self.assertEqual(_rozmer(out), (1920, 1080))

    def test_bez_vojst_vyplni_zvisle_video(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            a, out = d / "a.mp4", d / "m.mp4"
            _klip(a, 1280, 720, "gray")
            self.assertTrue(zabery.montage([(a, 1.0)], out))
            self.assertEqual(_rozmer(out), (1080, 1920))

    def test_grafika_vyradi_klip(self):
        import json
        import sqlite3
        con = zabery.connect(Path(tempfile.mkdtemp()) / "k.sqlite")
        for cid, js in (("a", {"grafika": 0.6, "deti": 0.0}), ("b", {"grafika": 0.01, "ludia": 0.0, "deti": 0.0})):
            zabery.upsert(con, {"id": cid, "subor": f"x/{cid}.mp4", "zdroj": "archive", "poskytovatel": "t", "licencia": "x",
                                })
            con.execute("UPDATE klipy SET ext_json=? WHERE id=?", (json.dumps(js), cid))
        con.commit()
        self.assertEqual({x for x in zabery.s_ludmi(con) if x in ("a", "b")}, {"a"})


class TestBezpecnyFilter(unittest.TestCase):
    def test_nezmerany_klip_nejde_do_vyberu(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE klipy(id TEXT, zdroj TEXT, ext_json TEXT)")
        con.executemany("INSERT INTO klipy VALUES(?,?,?)", [("a", "archive", "{}"), ("b", "archive", ""), ("c", "archive", "{}"), ("v", "vlastne", "")])
        self.assertEqual(zabery.nezmerane(con), set())       # meranie sa ešte nikdy nespustilo = staré správanie
        con.execute("CREATE TABLE kvalita_zmerane(id TEXT PRIMARY KEY)")
        con.executemany("INSERT INTO kvalita_zmerane VALUES(?)", [("a",), ("b",)])
        self.assertEqual(zabery.nezmerane(con), {"b", "c"})   # b bez CLIP, c bez merania; vlastné sa nefiltrujú


if __name__ == "__main__":
    unittest.main()
