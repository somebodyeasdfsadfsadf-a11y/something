"""Report ku každému videu (2026-12-20): čitateľné vysvetlenie, prečo video vyzerá tak, ako vyzerá.

Vedľa videa `<video>.mp4` vznikne `<video>.report.md` (pre človeka) a `<video>.report.json` (pre nástroje):
úryvok piesne, odkiaľ sú doby hudby, každý strih s odchýlkou od doby, každý záber s dôvodom výberu a vyradené
zábery s dôvodom, text na obrazovke a popis. Zápis reportu nikdy nezhodí render.
"""
from __future__ import annotations

import json
from pathlib import Path

FPS = 30
DOBA_V_TAKTE = 4
TOLERANCIA_MS = 1000 / FPS   # strih do jednej snímky od doby = na dobe


def analyza_strihov(dlzky: list[float], doby: list[float] | None, index0: int | None = None,
                    fps: int = FPS) -> list[dict]:
    """Pre každý strih (hranicu medzi zábermi) skutočný čas po zaokrúhlení na snímky, najbližšiu dobu a odchýlku."""
    import zostrih
    snimky = zostrih.pocty_snimok(list(dlzky), fps)
    out, k = [], 0
    for i, n in enumerate(snimky[:-1]):
        k += n
        t = k / fps
        row = {"strih": i + 1, "cas_s": round(t, 3), "doba_s": None, "odchylka_ms": None, "doba_v_takte": None,
               "na_dobe": False}
        if doby:
            j = min(range(len(doby)), key=lambda j: abs(doby[j] - t))
            row["doba_s"] = round(float(doby[j]), 3)
            row["odchylka_ms"] = round((t - float(doby[j])) * 1000, 1)
            row["na_dobe"] = abs(row["odchylka_ms"]) <= TOLERANCIA_MS + 0.1
            if index0 is not None:
                row["doba_v_takte"] = (index0 + j) % DOBA_V_TAKTE + 1
        out.append(row)
    return out


def _md(v: dict, rep: dict) -> str:
    L = [f"# Report videa {v.get('video_id', '?')}", ""]
    crow = v.get("caption_row") or {}
    L += ["## Úryvok piesne",
          f"- Pieseň: **{v.get('song', '?')}**, háčik **{v.get('hook_id', '?')}**",
          f"- Úsek: {float(v.get('start', 0)):.2f} s až {float(v.get('end', 0)):.2f} s "
          f"({float(v.get('end', 0)) - float(v.get('start', 0)):.1f} s)",
          "- Prečo tento úsek: háčik z `strategy/hooky.csv` (alebo automaticky z refrénu), "
          "začína pri prvom slove riadku a končí na konci riadku najbližšie k cieľovej dĺžke.",
          f"- Štýl: {(v.get('style') or {}).get('name', '?')}, účet: {v.get('ucet') or '-'}", ""]
    d = rep.get("doby") or {}
    L += ["## Rytmus"]
    if d:
        ist = f", istota {d['istota']:.2f}" if d.get("istota") is not None else ""
        L += [f"- Zdroj dôb: **{d.get('zdroj', '?')}**{ist}",
              f"- Tempo: {d.get('bpm') or '?'} BPM, dôb v úryvku: {d.get('pocet', 0)}"
              + (f", fáza v úryvku doladená o {d['doladenie_ms']:+.0f} ms" if d.get("doladenie_ms") else "")]
        if d.get("zdroj", "").startswith("tempo") or "zmeraná" in d.get("zdroj", ""):
            L.append("- Pozor: prvá doba nie je potvrdená. Potvrď ju v editore rytmu (Audio & beat alignment) "
                     "s metronómom a ulož, potom bude takt istý.")
    else:
        L.append("- **Doby sa nepodarilo zistiť, strihy nie sú na hudbe.** Zadaj BPM a prvú dobu v editore rytmu.")
    L.append("")
    strihy = rep.get("strihy") or []
    if strihy:
        mimo = [s for s in strihy if not s["na_dobe"]]
        L += ["## Strihy", f"{len(strihy)} strihov, {len(strihy) - len(mimo)} na dobe (do 1 snímky), {len(mimo)} mimo.", "",
              "| # | čas (s) | najbližšia doba (s) | odchýlka (ms) | doba v takte |", "|---|---|---|---|---|"]
        for s in strihy:
            ozn = "" if s["na_dobe"] else " **mimo**"
            L.append(f"| {s['strih']} | {s['cas_s']:.3f} | {s['doba_s'] if s['doba_s'] is not None else '-'} | "
                     f"{s['odchylka_ms'] if s['odchylka_ms'] is not None else '-'}{ozn} | {s['doba_v_takte'] or '-'} |")
        L.append("")
    zab = rep.get("zabery") or []
    if zab:
        L += ["## Zábery (v poradí vo videu)", "| # | dĺžka (s) | záber | zdroj | téma | film | prečo |", "|---|---|---|---|---|---|---|"]
        for i, z in enumerate(zab, 1):
            L.append(f"| {i} | {z.get('dlzka_s', 0):.2f} | `{z.get('subor', z.get('id'))}` | {z.get('zdroj', '')} | "
                     f"{z.get('niky', '')} | {z.get('film', '') or '-'} | {z.get('preco', '')} |")
        L.append("")
    elif v.get("clip"):
        L += ["## Záber", f"- `{Path(str(v['clip'])).name}` (jeden záber, bez zostrihu)", ""]
    vyr = rep.get("vyradene") or []
    if vyr:
        L += ["## Vyradené zábery"] + [f"- `{x.get('id')}`: {x.get('dovod')}" for x in vyr] + [""]
    L += ["## Text a popis",
          f"- Text na obrazovke: {v.get('overlay', '') or '-'}",
          f"- Popis: {crow.get('caption', '') or '-'}",
          f"- Nika: {crow.get('niche', '') or '-'}",
          "- Texty sú len zo `strategy/captions.csv`; nové kandidáty sa tam dostanú až po schválení v karte Popisky.", ""]
    return "\n".join(L)


def zapis(out: Path, v: dict) -> Path | None:
    """Zapíše report vedľa videa. Chyba sa len vypíše (render nikdy nezhodí)."""
    try:
        out = Path(out)
        rep = dict(v.get("report") or {})
        md = out.with_suffix(".report.md")
        md.write_text(_md(v, rep), encoding="utf-8")
        keys = ("video_id", "song", "hook_id", "start", "end", "overlay", "ucet", "clip", "klipy", "strih")
        data = {k: v.get(k) for k in keys}
        data["caption_row"] = v.get("caption_row")
        data["report"] = rep
        out.with_suffix(".report.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str),
                                                   encoding="utf-8")
        return md
    except Exception as e:  # noqa: BLE001
        print(f"  ! report videa sa nepodaril zapísať: {e}")
        return None
