import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bezpecnost  # noqa: E402

CFG = {"publish": {"buffer": {"ucty": [{"nazov": "tt-vnutro", "niky": ["introvert"]},
                                        {"nazov": "tt-hudba", "niky": ["muzikanti"]}]}}}
PR = {"bezpecne_popisy": ["a {title}", "b {title}"], "bezpecne_hashtagy": "#lavide"}


class PopisyUctyTest(unittest.TestCase):
    def setUp(self):
        bezpecnost._PRIDELENE.clear()
        p = mock.patch.object(bezpecnost, "ok", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(bezpecnost, "popisy_ostatnych", side_effect=lambda cfg, u: {k for k, x in bezpecnost._PRIDELENE.items() if x != u})
        p2.start()
        self.addCleanup(p2.stop)

    def test_two_accounts_never_share_a_caption(self):
        a = bezpecnost.bezpecny_popis_ucet("Špaky", "tt-vnutro", bezpecnost.popisy_ostatnych(CFG, "tt-vnutro"), 0, PR)
        b = bezpecnost.bezpecny_popis_ucet("Špaky", "tt-hudba", bezpecnost.popisy_ostatnych(CFG, "tt-hudba"), 0, PR)
        self.assertNotEqual(a, b)

    def test_exhausted_list_generates_new_unique_variants(self):
        out = set()
        for u in ("u1", "u2", "u3", "u4", "u5", "u6"):
            out.add(bezpecnost.bezpecny_popis_ucet("Špaky", u, bezpecnost.popisy_ostatnych(CFG, u), len(out), PR))
        keys = [bezpecnost._kluc_textu(x) for x in out]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(out), 6)   # viac než 2 predlohy: zvyšok je vygenerovaný

    def test_plan_check_duplicate_on_two_accounts_is_error(self):
        with mock.patch.object(bezpecnost, "popisy_ostatnych", return_value=set()):
            d = bezpecnost.over_popisy_planu(CFG, [("tt-vnutro", "poznáš to? Špaky"), ("tt-hudba", "poznáš to? Špaky #lavide")])
            self.assertEqual(len(d), 1)
            self.assertEqual(d[0]["ucty"], ["tt-hudba", "tt-vnutro"])
            self.assertEqual(bezpecnost.over_popisy_planu(CFG, [("tt-vnutro", "poznáš to? Špaky"), ("tt-hudba", "iný popis Špaky")]), [])

    def test_oprav_popis_replaces_caption_used_on_other_account(self):
        v1 = {"video_id": "x1", "title": "Špaky", "caption_row": {"niche": "introvert"}}
        v2 = {"video_id": "x2", "title": "Špaky", "caption_row": {"niche": "muzikanti"}}
        with mock.patch.object(bezpecnost, "skontroluj", return_value=[]), mock.patch.object(bezpecnost, "zapis"):
            c1 = bezpecnost.oprav_popis(CFG, v1, "rovnaký popis pre všetkých Špaky", 0, PR)
            c2 = bezpecnost.oprav_popis(CFG, v2, "rovnaký popis pre všetkých Špaky", 0, PR)
        self.assertEqual(c1, "rovnaký popis pre všetkých Špaky")
        self.assertNotEqual(bezpecnost._kluc_textu(c2), bezpecnost._kluc_textu(c1))


if __name__ == "__main__":
    unittest.main()
