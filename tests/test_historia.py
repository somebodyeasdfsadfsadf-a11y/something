import datetime as dt
import sys
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import historia as H  # noqa: E402
import fazy as F  # noqa: E402
import dosah as D  # noqa: E402

TZ = ZoneInfo("Europe/Bratislava")


def post(i, views, shares, avg=3.0, dur_ms=12000, ch="c1", when="2026-08-01T18:30:00.000Z"):
    return {"id": f"p{i}", "sentAt": when, "text": "noc #fyp", "channelId": ch, "channelService": "tiktok",
            "metrics": [{"type": "views", "value": views}, {"type": "shares", "value": shares},
                        {"type": "reactions", "value": 10}, {"type": "averageTimeWatched", "value": avg}],
            "assets": [{"video": {"durationMs": dur_ms}}] if dur_ms else []}


class HistoriaTest(unittest.TestCase):
    def test_row(self):
        r = H.row_from_post(post(1, 1000, 5, avg=3.0), {"c1": "tt-noc"}, {"c1": "la_wide"}, TZ)
        self.assertEqual((r["ucet"], r["hodina"], r["den"]), ("tt-noc", 20, "so"))
        self.assertEqual((r["dopozeranie"], r["zdiel_na_1000"]), ("0.25", "5.0"))
        self.assertEqual(r["hashtagy"], "#fyp")

    def test_row_without_length_or_low_views(self):
        r = H.row_from_post(post(2, 50, 1, dur_ms=None), {}, {}, TZ)
        self.assertEqual((r["dopozeranie"], r["zdiel_na_1000"], r["ucet"]), ("", "", "tiktok"))
        self.assertIsNone(H.row_from_post({**post(3, 10, 0), "channelService": "instagram"}, {}, {}, TZ))

    def test_prior_uses_last_year_only(self):
        old = [H.row_from_post(post(i, 1000, 30, when="2024-05-01T10:00:00Z"), {}, {}, TZ) for i in range(6)]
        new = [H.row_from_post(post(10 + i, 1000, 2), {}, {}, TZ) for i in range(6)]
        m, k = H.prior(old + new, today=dt.date(2026, 12, 14))
        self.assertAlmostEqual(m, 2.0)
        self.assertEqual(k, H.PSEUDO)
        self.assertIsNone(H.prior(old, today=dt.date(2026, 12, 14)))

    def test_account_bases(self):
        rows = [H.row_from_post(post(i, 300 + i, 0, ch="c1"), {"c1": "tt-noc"}, {}, TZ) for i in range(5)]
        rows[0]["datum"] = dt.date.today().isoformat()
        for r in rows:
            r["datum"] = dt.date.today().isoformat()
        self.assertEqual(H.account_bases(rows), {"tt-noc": 302})

    def test_threshold_prior_fades(self):
        rates = {"a": 10.0, "b": 0.0}
        self.assertAlmostEqual(F.threshold(rates), 5.0)
        self.assertAlmostEqual(F.threshold(rates, (2.0, 5.0)), (10 + 10) / 7)
        many = {str(i): 10.0 for i in range(95)}
        self.assertAlmostEqual(F.threshold(many, (0.0, 5.0)), 9.5)

    def test_dosah_uses_history_base(self):
        vs = [{"video_id": "v1", "ucet": "tt-noc", "datum": "2026-12-10", "zhliadnutia": 15.0 * 2, "vek_dni": 3}]
        out = D.classify([dict(v) for v in vs], {"tt-noc": 400})
        self.assertEqual(out[0]["stav"], "podozrenie")  # 30 < 10 % z 400 = 40
        out = D.classify([dict(v) for v in vs])
        self.assertEqual(out[0]["stav"], "ok")           # bez histórie len absolútna hranica 20


if __name__ == "__main__":
    unittest.main()
