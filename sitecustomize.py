"""Načíta sa pri štarte každého Pythonu, ktorý má PYTHONPATH na tento priečinok (nastavuje ho panel a automatika).
Každý podproces (ffmpeg, git, python) sa spustí bez konzolového okna (logika v bezokien.py), takže na pozadí nič nebliká
ani neotvára cmd. Zapína sa pri LAVIDE_BEZ_OKIEN=1 alebo keď proces nemá konzolu."""
try:
    import bezokien
    bezokien.aplikuj()
except Exception:  # noqa: BLE001  záplata nikdy nesmie zhodiť štart Pythonu
    pass
