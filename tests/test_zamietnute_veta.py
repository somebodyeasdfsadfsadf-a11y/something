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


def test_rovnaky_usek_v_jednom_videu():
    import zabery
    a = {"id": "ia-x-01", "rodic": "ia:x", "od_s": 10.0, "dlzka_s": 4.0}
    assert zabery.rovnaky_usek(a, dict(a, id="ia-x-01-v1"))                 # variant toho istého klipu
    assert zabery.rovnaky_usek(a, dict(a, id="ia-x-13", od_s=12.0))         # ten istý film, prekryv času
    assert not zabery.rovnaky_usek(a, dict(a, id="ia-x-02", od_s=30.0))     # iný úsek
    assert not zabery.rovnaky_usek(a, dict(a, id="ia-y-01", rodic="ia:y"))  # iný film


def test_rovnaky_obraz():
    import numpy as np
    import zostrih
    rng = np.random.default_rng(1)
    a = rng.normal(size=576).astype("float32")
    a = (a - a.mean()) / a.std()
    assert zostrih.rovnaky_obraz(a, a)
    assert not zostrih.rovnaky_obraz(a, rng.normal(size=576).astype("float32"))
