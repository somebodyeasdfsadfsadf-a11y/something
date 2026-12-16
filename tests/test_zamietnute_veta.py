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


def test_kompatibilne_volnost():
    import zabery
    a = {"zdroj": "archive", "rodic": "ia:a", "sirka": 640, "vyska": 480, "hladanie": "téma:mesto", "ext_json": None, "tagy": "", "niky": ""}
    b = {"zdroj": "archive", "rodic": "ia:b", "sirka": 1920, "vyska": 1080, "hladanie": "téma:dazd", "ext_json": None, "tagy": "", "niky": ""}
    assert not zabery.kompatibilne(a, b)
    assert not zabery.kompatibilne(a, b, 1)       # iná téma
    assert zabery.kompatibilne(a, b, 2)           # celý archív
    assert zabery.kompatibilne(a, dict(a, sirka=1920, vyska=1080), 1)   # ten istý film, iný pomer strán
