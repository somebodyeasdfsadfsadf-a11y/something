# Review & moderation update

## Čo sa zmenilo

- Moderovanie captionov je v existujúcej sekcii **Videá → Captiony**. Nie je potrebné používať platené ChatGPT API.
- Lokálny generátor používa pripravené lyric hooky, caption šablóny a hashtagové sady. Je konečný: nevymyslí neobmedzený počet unikátnych návrhov.
- Väčšie pripravené dávky sa dajú importovať cez CSV (max. 5 000 riadkov / 4,5 MB na import).
- Captiony najprv čakajú v samostatnej moderovacej SQLite fronte. Schválené sa zapisujú do `strategy/captions.csv`, ktoré číta existujúci renderer. Zamietnuté captiony sa do renderovania nedostanú.
- Rýchle moderovanie používa `D` schváliť, `A` zamietnuť, `S` preskočiť, `W` späť. Rozhodnutia sa ukladajú až po kliknutí na **Uložiť rozhodnutia**.
- Dávkové akcie sú obmedzené na 1 000 rozhodnutí. Ak čaká viac položiek, spracujú sa v ďalšej dávke.
- Výber „až 1 000 vo filtri“ nahradí predchádzajúci výber, takže sa staré vybrané položky nepridajú omylom z iného filtra.
- Import CSV validuje `lyric_ref` podľa aktívnych hookov zvolenej piesne a preskakuje duplicitné návrhy.
- V hlasovaní za zábery sa preferencia zvuku ukladá do prehliadača a platí pre všetky ďalšie klipy. Zmeny vykonané aj cez natívne ovládanie videa sa zapamätajú.
- V rýchlom review videí a záberov je odstránený viditeľný ukazovateľ hlasov/min. Plánovaná automatizácia/scheduler zostáva zachovaná.

## Odporúčaný pracovný postup

1. V **Videá → Captiony** vyber pieseň.
2. Vygeneruj malý lokálny batch alebo importuj CSV.
3. Použi filtre a **Rýchle moderovanie**.
4. Ulož rozhodnutia. Skontroluj počítadlo „Aktívne v renderovaní“.
5. Vytvor jedno skúšobné video a over, že sa použil správny caption.
6. Až potom spracuj väčšie dávky.

## Import CSV

Povinné stĺpce: `lyric_ref`, `on_screen_text`, `caption`.
Voliteľné: `hook_id`, `hashtags`, `niche`, `format`, `slot`.

`lyric_ref` musí zodpovedať aktívnemu hooku danej piesne v `strategy/hooky.csv`.

## Dôležité limity

- Lokálne šablónové generovanie nie je jazykový model; počet odlišných kombinácií závisí od hookov a šablón.
- Import: max. 5 000 riadkov na súbor.
- Moderovacie rozhodnutia: max. 1 000 na dávku.
- Schválený caption je dostupný existujúcemu výberu rendereru, ale neznamená to, že každé schválenie automaticky vytvorí jedno video. Renderer ho vyberá podľa piesne, hooku a pravidiel niky.
