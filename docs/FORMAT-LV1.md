# Formát LV-1 (opakovateľné videá)
Návrh a odôvodnenie: strategy/format/format-videa-v1-NAVRH.md v projekte. Čo je v kóde:
- `song.yaml`: `bpm`, `prvy_doch_s` (ručne) -> strihy vždy na hranici taktu (po 4 dobách, pri >160 BPM po 8). Bez nich detekcia dôb ako doteraz.
- Posledných 1,5 s videa sa nestrihá (`beats.plan_cuts(tail_s)`).
- `strategy/scenar-karty.csv` + `format_lv1.py`: scenár-karta (1 riadok = 1 video), šablóny T1 (veta+verš) a T2 (len verš), rytmy R1/R3.
- Tvrdé brány: hook ≤8 slov, bezpečnostné frázy, bezpečná zóna textu, strih v závere, true peak ≤ -1 dB.
- Anti-spam: jeden hook/skript = jeden účet navždy, aspoň každé 3. video na účte s vlastným záberom (`kontrola_sady`).
- Oficiálny zvuk: pieseň musí byť cez distribútora v knižnici TikToku, videá sa pripájajú na ňu (nie "original sound").
- `kontaktny_list()`: 4 snímky na schválenie jedným pohľadom (OK / nie + 1 slovo).
Fáza 0: 10 videí, 3 z nich A/B (so záberom kapely vs. bez), potom zamknúť šablónu s hodnotením ≥9.
