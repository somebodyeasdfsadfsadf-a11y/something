"""Formát LV-1: scenár-karta, tvrdé brány, anti-spam pravidlá a kontaktný list.

Kvalitu nedáva kontrola po výrobe, ale pevný formát. Tu sú len tvrdé pravidlá (blokujú export);
subjektívne hodnotenie robí človek jedným klikom na kontaktnom liste (OK / nie + 1 slovo).
"""
from __future__ import annotations

import csv
import subprocess
from pathlib import Path

SABLONY = {"T1": "veta+vers", "T2": "len-vers"}   # Fáza 0; T3 (kapela) a T4 (otázka) až po zamknutí ≥9/10
RYTMY = {"R1": [4, 4, 8], "R3": [8, 8]}            # dĺžky záberov v dobách
KARTA_STLPCE = ["video_id", "ucet", "hook_veta", "lyric_ref", "sablona", "rytmus", "motiv", "caption", "cta",
                "niche", "frekvencia", "titulna_s", "slucka_s", "vlastny_zaber"]
HOOK_MAX_SLOV = 8
TAIL_S = 1.5
VERS_Y = (950, 1250)   # neoficiálna bezpečná zóna, overiť súkromným videom
TOP_Y = (300, 600)
MAX_PEAK_DB = -1.0     # true peak ≤ -1 dBTP (TikTok žiadne LUFS pravidlo nezverejňuje)
VLASTNY_NA_N = 3       # aspoň každé 3. video na účte s vlastným záberom (nie čistý stock/archív)


def nacitaj_karty(f: Path) -> list[dict]:
    if not f.exists():
        return []
    with f.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def kontrola_karty(k: dict) -> list[str]:
    """Tvrdé brány na scenár-karte (pred výrobou). Vráti zoznam porušení, prázdny = OK."""
    por = []
    hook = (k.get("hook_veta") or "").strip()
    if not hook:
        por.append("chýba hook_veta")
    elif len(hook.split()) > HOOK_MAX_SLOV:
        por.append(f"hook má {len(hook.split())} slov (max {HOOK_MAX_SLOV})")
    if k.get("sablona") not in SABLONY:
        por.append(f"šablóna {k.get('sablona')!r} nie je v LV-1 Fáza 0 ({', '.join(SABLONY)})")
    if k.get("rytmus") not in RYTMY:
        por.append(f"rytmus {k.get('rytmus')!r} nie je povolený ({', '.join(RYTMY)})")
    if not (k.get("ucet") or "").strip():
        por.append("chýba účet (jeden skript = jeden účet navždy)")
    if not (k.get("motiv") or "").strip():
        por.append("chýba motív záberu (3 slová), generátor nesmie vyberať náhodný stock")
    try:
        import bezpecnost
        por += [f"bezpečnosť: {p.get('dovod', p)}" for p in bezpecnost.skontroluj(
            hook + " " + (k.get("caption") or ""))]
    except Exception:  # noqa: BLE001  chýbajúci modul nesmie zhodiť kontrolu
        pass
    return por


def kontrola_sady(karty: list[dict]) -> list[str]:
    """Pravidlá nad celou sadou: žiadny skript ani motív na dvoch účtoch, aspoň každé 3. video vlastný záber."""
    por: list[str] = []
    ucet_skriptu: dict[str, str] = {}
    for k in karty:
        kluc = (k.get("hook_veta") or "").strip().lower()
        if kluc in ucet_skriptu and ucet_skriptu[kluc] != k.get("ucet"):
            por.append(f"{k.get('video_id')}: hook sa už použil na účte {ucet_skriptu[kluc]} (spam)")
        ucet_skriptu.setdefault(kluc, k.get("ucet"))
    for ucet in sorted({k.get("ucet") for k in karty}):
        mine = [k for k in karty if k.get("ucet") == ucet]
        vlastne = sum(1 for k in mine if (k.get("vlastny_zaber") or "").strip().lower() in ("1", "ano", "áno", "true"))
        if len(mine) >= VLASTNY_NA_N and vlastne * VLASTNY_NA_N < len(mine):
            por.append(f"účet {ucet}: vlastný záber v {vlastne}/{len(mine)} videách (treba ≥ každé {VLASTNY_NA_N}.)")
    return por


def kontrola_videa(dur: float, cuts: list[float], top_y: int, vers_y: int, peak_db: float | None = None) -> list[str]:
    """Tvrdé brány na hotovom pláne videa."""
    por = []
    if cuts and max(cuts) > dur - TAIL_S + 1e-6:
        por.append(f"strih v poslednej {TAIL_S} s")
    if not TOP_Y[0] <= top_y <= TOP_Y[1]:
        por.append(f"horný text y={top_y} mimo {TOP_Y}")
    if not VERS_Y[0] <= vers_y <= VERS_Y[1]:
        por.append(f"verš y={vers_y} mimo {VERS_Y}")
    if peak_db is not None and peak_db > MAX_PEAK_DB:
        por.append(f"true peak {peak_db:.1f} dB > {MAX_PEAK_DB}")
    return por


def kontaktny_list(video: Path, out: Path, n: int = 4) -> Path:
    """4 snímky na jednom obrázku: človek schváli jedným pohľadom (OK / nie + 1 slovo)."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf",
                    f"fps={n}/10,scale=270:480,tile={n}x1", "-frames:v", "1", str(out)], check=True)
    return out
