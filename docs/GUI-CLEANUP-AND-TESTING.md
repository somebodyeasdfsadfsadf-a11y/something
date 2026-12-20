# LaVide – upratané GUI a bezpečné testovanie

## Čo sa zmenilo

- Hlavná navigácia zobrazuje iba každodenný pracovný tok: **Prehľad → Vytvárať videá → Kontrola videí → Knižnica záberov → Publikovanie**.
- **Pipeline a história** je samostatná pracovná položka, nie sú skryté v starom denníku.
- Menej používané a staršie obrazovky sú v zbalenej skupine **Ďalšie nástroje**.
- Skupina Ďalšie nástroje sa pri otvorení pomocnej obrazovky rozbalí a pri návrate na hlavnú obrazovku sa opäť zbalí.
- Domovská obrazovka poskytuje priame skratky na vytvorenie videa, kontrolu videí, knižnicu a publikovanie.
- Experimentálne Content Studio s externým plateným API už nie je súčasťou bežného GUI. Jeho starý backend nie je súčasťou hlavného používateľského toku.
- Opravená chyba HTML, ktorá vykresľovala experimentálny panel mimo pracovnej plochy pri ľavom menu.

## Odporúčaný spôsob testovania

1. Otvor **Prehľad → Otvoriť testovacie centrum**.
2. Spusti **Kontrolu pripravenosti**. Kontrola je lokálna a nevolá externé API. Zapíše však jeden záznam do histórie Pipeline.
3. V **Vytvárať videá** vyber pieseň a spusti jedno **testovacie video**.
4. Testovací render vytvorí súbor v `output/` a môže aktualizovať captions/hooky vybranej piesne. Nevolá Buffer ani TikTok, nič nepublikuje a nespúšťa Git synchronizáciu.
5. Výsledok skontroluj v **Kontrola videí** a stav/logy v **Pipeline a história**.
6. V Testovacom centre môžeš použiť **Náhľad Buffer plánu**. Je to read-only externé API volanie; nevytvára príspevky ani nenahráva videá.
7. Skutočné plánovanie je samostatná operácia v **Publikovaní**. Použi ju až po kontrole videa, captionu a plánu.

## Rozdiel medzi bezpečným testom a publikovaním

| Operácia | Čo robí | Externé volanie | Zapisuje dáta |
|---|---|---|---|
| Kontrola pripravenosti | Overí lokálne knižnice, FFmpeg, súbory a priečinky | Nie | Iba záznam výsledku do Pipeline |
| Testovací render | Vytvorí jedno lokálne video | Nie | Áno, výstup a prípadná aktualizácia captions/hookov |
| Náhľad Buffer plánu | Načíta plán a dostupné kanály | Áno, read-only | Lokálny záznam behu v Pipeline |
| Doplniť Buffer frontu | Nahrá/naplánuje príspevky podľa konfigurácie | Áno | Áno, skutočná zmena v Bufferi |

## Poznámky k vydaniu

- Toto vydanie upratuje navigáciu a testovací tok. Nejde o kompletný prepis všetkých starších obrazoviek.
- Staršie nástroje zostávajú v **Ďalšie nástroje**, aby sa nestratili existujúce funkcie.
- Automatický orchestrator a plný autopilot ešte nie sú implementované.
- Kompletná historická testovacia sada je rozsiahla a v tomto prostredí prekročila časový limit. Relevantná sada GUI, diagnostiky, Pipeline a Publishing Engine bola spustená samostatne a prešla.
