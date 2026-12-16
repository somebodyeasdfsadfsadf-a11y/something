import iarchiv
import zamietnute


def test_skore0_neutralny_film_prejde():
    ok, skore, _ = iarchiv.predfilter({"title": "Untitled reel", "description": ""},
                                      {"povolene": ["city"], "zakazane": ["war"], "min_skore": 0})
    assert ok and skore == 0


def test_zakazane_slovo_stale_zamietne():
    ok, _, _ = iarchiv.predfilter({"title": "War footage", "description": ""},
                                  {"povolene": ["city"], "zakazane": ["war"], "min_skore": 0})
    assert not ok


def test_veta_je_jedna_slovenska_veta():
    v = zamietnute.veta("obsah: skóre 0 (povolené: -; zakázané: -)")
    assert "skóre" not in v and v.endswith(".")
