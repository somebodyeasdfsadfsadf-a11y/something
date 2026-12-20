"""Doplní frontu Buffera (bezplatný plán) zo zložky na zverejnenie: TikTok, Instagram Reels, YouTube Shorts.

    python tools/buffer_fronta.py            # doplní frontu (najviac 10 čakajúcich na kanál)
    python tools/buffer_fronta.py --kanaly   # len vypíše pripojené kanály v Bufferi

Buffer má oficiálny prístup k API sietí, takže videá sa v naplánovanom čase zverejnia samé, verejne.
Free plán drží najviac 10 naplánovaných príspevkov na kanál, preto sa fronta dopĺňa priebežne:
po príprave videí, pri spustení panela, tlačidlom v karte Buffer alebo denne cez buffer.bat / buffer.sh.
Predpoklad: BUFFER_API_KEY v .env (publish.buffer.com/settings/api) a kanály pripojené v Bufferi.
Viac účtov (publish.buffer.ucty): každé video ide na každej sieti len na jeden účet, podľa niky.
Pozor: TikTok cez API = zvuk „original sound“, zhliadnutia sa nepripočítajú k oficiálnej skladbe LaVide.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import beh  # noqa: E402
import pipeline_runs  # noqa: E402
import publikovanie as pub  # noqa: E402
from tiktok_login import ENV, read_env  # noqa: E402


def buffer_cfg(cfg: dict) -> dict:
    """publish.buffer z config.yaml s predvolenými hodnotami."""
    b = (cfg.get("publish") or {}).get("buffer") or {}
    return {"enabled": bool(b.get("enabled", False)),
            "platforms": [pl for pl in (b.get("platforms") or list(pub.PLATFORMS)) if pl in pub.PLATFORMS],
            "limit": int(b.get("limit_na_kanal", pub.BF_LIMIT)),
            "ucty": list(b.get("ucty") or []),
            "krizovy": float(b.get("krizovy_podiel") or 0.0),
            "vyrovnaj": int(b.get("vyrovnaj_rozdiel", 0))}


def api_key() -> str:
    return os.environ.get("BUFFER_API_KEY") or read_env(ENV).get("BUFFER_API_KEY", "")


def vrat_na_spravny_ucet(folder: Path, tz, rq, key: str, ucty: list[dict], meta: dict, log=print) -> int:
    """Naplánované video na účte, do ktorého niky nepatrí, sa zmaže v Bufferi (video ostáva v zložke a bf_fill ho
    naplánuje na správny účet; ak žiadny účet jeho niky nemá, nezverejní sa)."""
    niky = {str(u.get("nazov")): set(u.get("niky") or []) for u in ucty}
    rec = pub.bf_record(folder)
    n = 0
    for it in pub.folder_items(folder, tz, dt.datetime.now(tz)):
        vid = it["mp4"].stem.split("_", 1)[-1]
        nika = (meta.get(vid) or {}).get("nika", "")
        e = rec.get(it["kluc"]) or {}
        for ucet, x in list((e.get("kanaly") or {}).items()):
            if ucet in niky and niky[ucet] and nika not in niky[ucet] and x.get("post_id"):
                try:
                    pub.bf_delete_post(rq, key, x["post_id"])
                except Exception as ex:  # noqa: BLE001
                    log(f"  ! {it['kluc']}: {ex}")
                    continue
                e["kanaly"].pop(ucet, None)
                n += 1
    if n:
        pub.bf_save(folder, rec)
    return n


def uvolni_preplnene(folder: Path, tz, rq, key: str, rozdiel: int, n_ucty: int = 3, log=print) -> int:
    """Účet, ktorý má vo fronte o `rozdiel`+ viac príspevkov ako najprázdnejší, dostane ich najneskoršie zo fronty späť
    (zmaže ich v Bufferi); bf_fill ich hneď naplánuje na najmenej vyťažené účty v tých istých časoch."""
    now = dt.datetime.now(tz)
    rec = pub.bf_record(folder)
    items = pub.folder_items(folder, tz, now)
    by_acc: dict[str, list[tuple[dt.datetime, dict, str]]] = {}
    for it in items:
        for ucet, x in ((rec.get(it["kluc"]) or {}).get("kanaly") or {}).items():
            if x.get("post_id"):
                by_acc.setdefault(ucet, []).append((it["cas"], x, it["kluc"]))
    total = sum(len(v) for v in by_acc.values())
    fair = -(-total // max(n_ucty, 1))  # férový podiel zhora
    freed = 0
    for ucet in list(by_acc):
        lst = sorted(by_acc[ucet], key=lambda r: r[0])
        if len(lst) < fair + rozdiel:
            continue
        while len(lst) > fair:
            _, x, kluc = lst.pop()  # najneskoršie
            try:
                pub.bf_delete_post(rq, key, x["post_id"])
            except Exception as ex:  # noqa: BLE001
                log(f"  ! vyrovnanie {kluc}: {ex}")
                break
            rec[kluc]["kanaly"].pop(ucet, None)
            freed += 1
    if freed:
        pub.bf_save(folder, rec)
        log(f"  i vyrovnanie front: {freed} príspevkov uvoľnených z preplnených účtov")
    return freed


def fix_unsafe_captions(folder: Path, tz, rq, key: str, log=print) -> int:
    """Popis naplánovaného videa neprejde: zmaž príspevok v Bufferi, prepíš popis bezpečným; bf_fill ho hneď
    naplánuje znova v tom istom čase. Video (text na obrazovke) sa nemení."""
    import bezpecnost
    import lavide
    cfg_f = lavide.load_config(ROOT / "config.yaml")
    rec = pub.bf_record(folder)
    n = 0
    for it in pub.folder_items(folder, tz, dt.datetime.now(tz)):
        cap = pub.read_item_texts(it["txt"]).get("tiktok", "")
        por = bezpecnost.skontroluj(cap)
        if not por:
            continue
        vid = it["mp4"].stem.split("_", 1)[-1]
        e = rec.get(it["kluc"]) or {}
        ucty_it = list((e.get("kanaly") or {}))
        try:
            for ucet, x in list((e.get("kanaly") or {}).items()):
                if x.get("post_id"):
                    pub.bf_delete_post(rq, key, x["post_id"])
                del e["kanaly"][ucet]
        except Exception as ex:  # noqa: BLE001
            log(f"  ! {it['kluc']}: {ex}")
            continue
        pub.bf_save(folder, rec)
        title = vid.split("-", 1)[0].capitalize()
        if ucty_it:   # popis vlastný pre účet, nikdy rovnaký ako na inom účte
            safe = bezpecnost.bezpecny_popis_ucet(title, ucty_it[0], bezpecnost.popisy_ostatnych(cfg_f, ucty_it[0]), n)
        else:
            safe = bezpecnost.bezpecny_popis(title, n)
        it["txt"].write_text(f"=== TIKTOK (popis) ===\n{safe}\n", encoding="utf-8")
        bezpecnost.zapis("popis vo fronte", vid, cap, por, "nahradené bezpečným popisom, čas ostáva")
        n += 1
    return n


def unsafe_items(folder: Path, tz, rows: list[dict], log=print) -> list[str]:
    """video_id naplánovaných (ešte nezverejnených) videí, ktorých popis, text na obrazovke alebo nika neprejde
    pravidlami bezpecnost.yaml. Text na obrazovke a nika sú z logu videí."""
    import bezpecnost
    by_vid = {r.get("video_id"): r for r in rows if r.get("video_id")}
    out = []
    for it in pub.folder_items(folder, tz, dt.datetime.now(tz)):
        vid = it["mp4"].stem.split("_", 1)[-1]
        r = by_vid.get(vid) or {}
        por = []
        for kde, t in (("text na obrazovke vo fronte", r.get("text_na_obrazovke", "")),):
            p = bezpecnost.skontroluj(t)
            if p:
                bezpecnost.zapis(kde, vid, t, p, "stiahnuté z Buffera, vyrobí sa náhrada")
                por += p
        if r.get("nika"):
            p = bezpecnost.nika_ok(r["nika"])
            if p:
                bezpecnost.zapis("nika vo fronte", vid, r["nika"], p, "stiahnuté z Buffera, vyrobí sa náhrada")
                por += p
        if por and vid not in out:
            out.append(vid)
    return out


def paused_accounts(ucty: list[dict], log=print, stavy: dict | None = None) -> tuple[list[dict], list[str]]:
    """Kontrola dosahu (tools/dosah.py): účet s pravdepodobne potlačeným dosahom dostane pauzu,
    nové videá naň nejdú, kým sa čísla nespravia. Vráti (účty na plnenie, pozastavené)."""
    if stavy is None:
        try:
            import dosah
            stavy = dosah.run(dry=True)["ucty"]
        except Exception as e:  # noqa: BLE001 – kontrola nesmie zastaviť celé postovanie
            log(f"  ! kontrola dosahu zlyhala: {e}")
            stavy = {}
    stop = [n for n, s in stavy.items() if s.get("stav") == "potlacenie"]
    for n in stop:
        log(f"  ! účet {n}: pravdepodobne potlačený dosah, nové videá naň teraz nejdú (pauza, kým sa čísla nespravia)")
    return [u for u in ucty if str(u.get("nazov")) not in stop], stop


def run(cfg: dict, rq, log=print) -> dict:
    """Bezpečne doplní Buffer queue a každú fázu zaznamená do Pipeline Runs."""
    import lavide

    tracker, owns_run = pipeline_runs.current_run("Publishing Engine – Buffer queue", {
        "engine": "publishing", "provider": "buffer", "mode": "schedule"
    })
    try:
        with tracker.stage("buffer_validate", "Kontrola Buffer nastavení"):
            bc = buffer_cfg(cfg)
            if not bc["enabled"]:
                log("-> Buffer je vypnutý (publish.buffer.enabled: false): nič sa nenahráva ani nedopĺňa.")
                if owns_run:
                    tracker.finish("warning", "Buffer je vypnutý; nevykonali sa žiadne zmeny.")
                return {"odoslane": {}, "vo_fronte": {}, "chyba_kanal": [], "pozastavene": [], "vypnuty": True}
            key = api_key()
            if not key:
                raise RuntimeError("Chýba BUFFER_API_KEY: vlož ho v nastaveniach LaVide.")
            folder = lavide.publish_folder(cfg)
            tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
            rows = lavide.read_log(cfg)
            meta = {r["video_id"]: {"nika": r.get("nika", ""), "styl": r.get("styl", "")} for r in rows if r.get("video_id")}
            if not folder.exists():
                raise RuntimeError(f"Zložka na publikovanie neexistuje: {folder}")
            log(f"  i Publishing Engine: {len(rows)} riadkov logu, cieľ {folder}")

        with tracker.stage("buffer_safety", "Kontrola bezpečnosti popisov a videí"):
            fixed = fix_unsafe_captions(folder, tz, rq, key, log)
            if fixed:
                log(f"  ! PR-bezpečnosť: {fixed} popisov vo fronte nahradených bezpečnými (video ostáva v pláne)")
            bad = unsafe_items(folder, tz, rows, log)
            if bad:
                gone, errs = pub.zrus_videa(folder, set(bad), tz, rq, key)
                for e in errs:
                    log(f"  ! {e}")
                by_song: dict[str, dict[str, int]] = {}
                for vid in bad:
                    by_song.setdefault(vid.split("-", 1)[0], {})[vid] = 0
                for song, votes in by_song.items():
                    lavide.set_votes(cfg, song, votes)
                log(f"  ! PR-bezpečnosť: {len(gone)} videí stiahnutých z plánu (dôvod v karte Bezpečnosť)")
                rows = lavide.read_log(cfg)
                lavide.write_log(cfg, [r for r in rows if r.get("video_id") not in gone or r.get("stav") == "publikovane"])
                rows = lavide.read_log(cfg)
            tracker.log(f"Bezpečnostná kontrola dokončená; opravené popisy: {fixed}, blokované videá: {len(bad)}", "info", "Buffer")

        retry_stage = tracker.stage_start("buffer_recovery", "Kontrola a obnova zlyhaných príspevkov")
        retry_started = __import__("time").monotonic()
        retry_warning = False
        try:
            rr = pub.bf_retry_failed(rq, key, folder, tz, log=log)
            if rr["chyba"]:
                log(f"  i Buffer: {rr['chyba']} príspevkov s chybou, znova naplánovaných {rr['znova']}, vzdaných {rr['vzdane']}")
            tracker.log(f"Kontrola chýb: {rr['chyba']}; opakované pokusy: {rr['znova']}; odložené: {rr['vzdane']}", "info", "Buffer")
        except Exception as ex:  # noqa: BLE001 – recovery nesmie zrušiť plánovanie nových príspevkov
            retry_warning = True
            log(f"  ! kontrola chýb Buffera: {ex}")
            tracker.log(f"Kontrola zlyhaných príspevkov zlyhala: {ex}", "warning", "Buffer")
        tracker.stage_finish(retry_stage, "warning" if retry_warning else "ok", duration_s=__import__("time").monotonic() - retry_started)

        with tracker.stage("buffer_account_routing", "Kontrola priradenia účtov"):
            if bc["vyrovnaj"]:
                freed = uvolni_preplnene(folder, tz, rq, key, bc["vyrovnaj"], max(len(bc["ucty"]), 1), log)
                tracker.log(f"Vyrovnanie účtov uvoľnilo {freed} miest vo fronte.", "info", "Buffer")
            vratene = vrat_na_spravny_ucet(folder, tz, rq, key, bc["ucty"], meta, log)
            if vratene:
                log(f"  i {vratene} videí vo fronte bolo na cudzom účte, stiahnuté z Buffera (naplánujú sa na účet svojej niky)")
            ucty, stop = paused_accounts(bc["ucty"], log)
            if bc["ucty"] and not ucty:
                log("  ! všetky účty majú pozastavené postovanie (potlačený dosah), nič nové sa nenaplánuje")
                if owns_run:
                    tracker.finish("warning", "Všetky účty sú pozastavené; neboli naplánované nové príspevky.")
                return {"odoslane": {}, "vo_fronte": {}, "chyba_kanal": [], "pozastavene": stop}

        with tracker.stage("buffer_queue_fill", "Nahratie videí a plánovanie príspevkov"):
            res = pub.bf_fill(rq, key, folder, bc["platforms"], tz, bc["limit"], log=log,
                              accounts=ucty, meta=meta, krizovy=bc["krizovy"], vyrovnaj=bc["vyrovnaj"],
                              tracker=tracker)
            res["pozastavene"] = stop

        with tracker.stage("buffer_plan_export", "Uloženie publikačného plánu a manifestu"):
            skip = pub.bf_done_keys(folder)
            pub.write_plan(folder / "PLAN.md", rows, skip=skip)
            pub.write_plan(lavide.p(cfg, "log_csv").with_name("na-zverejnenie.md"), rows, skip=skip)
            tracker.artifact(folder / pub.BF_ZAZNAM, "publishing_manifest", "Buffer queue manifest")
            tracker.artifact(folder / "PLAN.md", "publishing_plan", "Plán publikovania")

        sent = sum(res.get("odoslane", {}).values())
        queued = sum(res.get("vo_fronte", {}).values())
        summary = f"Naplánované nové príspevky: {sent}; čakajúce miesta vo fronte: {queued}; chýbajúce kanály: {len(res.get('chyba_kanal', []))}."
        tracker.log(summary, "info", "Publishing Engine")
        if owns_run:
            tracker.finish("warning" if res.get("chyba_kanal") else "ok", summary)
        return res
    except BaseException as ex:
        if owns_run:
            tracker.finish("error", f"{type(ex).__name__}: {ex}")
        raise


def stiahni_vsetko(cfg: dict, rq, log=print) -> int:
    """Núdzové zastavenie: zruší v Bufferi VŠETKY naplánované (ešte nezverejnené) príspevky zo záznamu .buffer.json.
    Videá ostávajú v zložke, nič sa nemaže; po zapnutí Buffera sa naplánujú znova (po kontrole textov)."""
    import lavide
    key = api_key()
    if not key:
        raise RuntimeError("Chýba BUFFER_API_KEY.")
    folder = lavide.publish_folder(cfg)
    tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
    now = dt.datetime.now(tz)
    rec = pub.bf_record(folder)
    n = 0
    for k, e in rec.items():
        for ucet, x in list((e.get("kanaly") or {}).items()):
            try:
                if dt.datetime.fromisoformat(x["due"]) <= now or not x.get("post_id"):
                    continue
                pub.bf_delete_post(rq, key, x["post_id"])
                del e["kanaly"][ucet]
                n += 1
                log(f"  ✖ zrušené: {ucet} {k}")
            except Exception as ex:  # noqa: BLE001
                log(f"  ! {ucet} {k}: {ex}")
    pub.bf_save(folder, rec)
    return n


def zoznam_fronty(cfg: dict, log=print) -> int:
    """Vypíše všetko vo fronte (účet, čas, popis) a označí, čo neprejde filtrom textov. Nič nemení."""
    import bezpecnost
    import lavide
    folder = lavide.publish_folder(cfg)
    tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
    now = dt.datetime.now(tz)
    by = {r.get("video_id"): r for r in lavide.read_log(cfg)}
    zle = 0
    for k, e in sorted(pub.bf_record(folder).items()):
        for ucet, x in (e.get("kanaly") or {}).items():
            try:
                if dt.datetime.fromisoformat(x["due"]) <= now:
                    continue
            except (KeyError, ValueError):
                continue
            vid = Path(k).stem.split("_", 1)[-1]
            cap = pub.read_item_texts((folder / k).with_suffix(".txt")).get("tiktok", "")
            scr = (by.get(vid) or {}).get("text_na_obrazovke", "")
            bad = bool(bezpecnost.skontroluj(cap) or bezpecnost.skontroluj(scr))
            zle += bad
            log(f"  {'✖' if bad else '✓'} {x['due'][:16]} {ucet:10} {vid}  popis: {cap[:60]!r}  obraz: {scr[:60]!r}")
    log(f"  -> {zle} príspevkov neprejde filtrom")
    return zle


def main() -> None:
    if any(x in sys.argv for x in ("--kanaly", "zoznam")):
        return _main()
    with beh.beh("planovanie", "Buffer: doplnenie fronty"):
        _main()


def _main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    import requests
    import lavide

    cfg = lavide.load_config(ROOT / "config.yaml")
    try:
        if "--kanaly" in sys.argv:
            key = api_key()
            for c in pub.bf_channels(requests, key, pub.bf_org(requests, key)):
                print(f"  {c['service']:10} {c['name']}  ({c['id']})")
            return
        if "stiahni-vsetko" in sys.argv:
            print(f"-> zrušených {stiahni_vsetko(cfg, requests)} naplánovaných príspevkov v Bufferi")
            return
        if "zoznam" in sys.argv:
            zoznam_fronty(cfg)
            return
        if not buffer_cfg(cfg)["enabled"]:   # vypnutý Buffer nič nenahráva ani nedopĺňa, nech ho spúšťa čokoľvek (panel, automat)
            print("-> Buffer je vypnutý (publish.buffer.enabled: false): nič sa nenahráva ani nedopĺňa.")
            return
        res = run(cfg, requests)
    except (RuntimeError, KeyError, requests.RequestException) as e:
        sys.exit(f"! Buffer: {e}")
    sent = sum(res["odoslane"].values())
    q = ", ".join(f"{pl} {n}" for pl, n in res["vo_fronte"].items())
    print(f"-> Buffer: {sent} nových príspevkov naplánovaných. Vo fronte: {q}.")


if __name__ == "__main__":
    main()
