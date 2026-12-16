# TikTok: detekcia spamu a neautentického správania (obranný výskum)

Cieľ: vyhnúť sa neoprávneným strikom. Nič z tohto nie je implementované. Stav: 2026-12-16.

## Overené fakty (oficiálne zdroje)
Zdroj A: https://www.tiktok.com/community-guidelines/en/integrity-authenticity/
- Spam = účty prevádzkované "in bulk", "through unauthorized automation" alebo na masové komerčné šírenie. Zakázané sú aj "networks of accounts that represent similar entities or post similar content" ak vedú ľudí inam.
- Viac účtov je povolených "for authentic creative expression, but not for deceptive purposes". Zakázané: rozkladať porušenia na viac účtov po banu, otvárať nový účet po bane za závažné porušenie.
- Unoriginal: z For You feedu sú vylúčené videá "imported or uploaded without any new or creative edits", s cudzím viditeľným vodoznakom, len GIF. Cudzie autorské práva sa odstraňujú.
- Pri klamlivom správaní účtov hrozí ban účtu a možno aj nových účtov.
- Výraz "unauthorized automation" nie je definovaný (nejasné, čo je povolené).

Zdroj B: https://newsroom.tiktok.com/en-eu/how-tiktok-counters-deceptive-behaviour
- TikTok sleduje správanie účtov a technické prepojenia, nielen obsah: koordinácia (rovnaká entita, rovnaké zariadenia), klamanie (skrývanie polohy, falošné persóny). Cielené sú hlavne influenčné siete, hromadné vytváranie účtov, predaj followerov, recidivisti po bane. IP sa výslovne nespomína, zariadenia a skrývanie polohy áno.

Zdroj C: https://developers.tiktok.com/docs/en/content-sharing-guidelines (Content Posting API)
- Neauditovaný klient: max 5 používateľov za 24 h a všetky posty len SELF_ONLY (súkromné). Po audite sa to uvoľní.
- Limit cca 15 postov denne na tvorcu naprieč všetkými klientmi.
- Aplikácia nesmie byť nástroj na nahrávanie na účty, ktoré spravuješ ty alebo tvoj tím, a nesmie kopírovať obsah z iných platforiem. Neprijateľné je pridávať vodoznaky/logá. Vyžaduje sa súhlas používateľa a výber súkromia bez predvolenej hodnoty.
- Dôsledok: priame API postovanie vlastných viacerých účtov je mimo zámeru programu, takže je to riziko samo o sebe.

Zdroj D: https://newsroom.tiktok.com/supporting-creators-with-an-updated-account-enforcement-system?lang=en
- Strike expiruje po 90 dňoch. Strikes sa počítajú podľa funkcie/pravidla, prahy sa líšia podľa závažnosti (spam = nižšia závažnosť, teda vyšší prah). Odvolanie je možné, platné odvolanie strike zruší. Stav účtu je na stránke "Account status".

## Dohady (nepotvrdené, hlavne vendori predávajúci multi-account služby)
- "Shadowban za duplicitný obsah", reposty majú 0-200 views, zariadenie/SIM/IP ovplyvňujú dosah (tokportal.com, conbersa.ai). Bez dát, majú záujem predávať služby. Berieme ako hypotézu, nie fakt.
- Presné prahy frekvencie, "zahrievanie" účtu: žiadny oficiálny zdroj.
- Robustnejší poznatok: TikTok verejne hovorí o signáloch zariadenie, poloha, koordinácia (zdroj B), takže zdieľané zariadenie/IP pre viac účtov je rozumné brať ako riziko.

## Signály nášho systému a čo robiť legitímne
| Signál | Riziko | Legitímna zmena |
|---|---|---|
| Viac účtov (fanpage siete) | Stredné až vysoké, ak pôsobia ako sieť "similar content" smerujúca na jednu kapelu bez transparentnosti | Každý účet s vlastnou identitou a tematikou (fan účet, denník, lyrics), nie klony. Neklamať o pôvode. Dokonca zvážiť v biu uviesť prepojenie s LaVide |
| Rovnaké zdroje klipov | Stredné: "bez nových tvorivých úprav" = vylúčenie z FYF (nie strike, ale mŕtvy dosah) | Reálna úprava: iný strih, vlastný text/titulky, iná hudobná časť, nie len ďalší filter. Používať vlastné zábery a licencované stock |
| Rovnaké texty/captiony | Vysoké (spam "similar content") | Unikátne captiony na účet (už máte gen_captions a hooky; kontrolovať, aby sa nekopírovali medzi účtami) |
| Frekvencia | Nízke až stredné | Držať sa ľudského rytmu (1-3 posty/deň/účet), nepravidelné časy, nie bloky v rovnakú minútu na všetkých účtoch |
| Rovnaká IP/zariadenie | Stredné (zdroj B: zdieľané zariadenia sú signál koordinácie) | Neprihlasovať všetky účty z jedného zariadenia naraz bez dôvodu, nepoužívať VPN meniace polohu; pri VM/PC konfigurácii to zvážiť. Dohad, ako silný signál to je |
| Automatizované postovanie | Vysoké pre neoficiálne boty (neautorizovaná automatizácia = spam). API s nauditom je mimo zámeru pre správu vlastných účtov | Generovať video automaticky je v poriadku, publikovať natívne v aplikácii alebo cez oficiálne naplánovanie TikTok Studio. Nepoužívať neoficiálne boty/emulátory |
| Zahriatie účtu | Nízke samo o sebe, ale hromadné vytváranie účtov je cielené | Vytvárať účty postupne, reálne ich používať (prezeranie, ľudské lajky), nič nekupovať |
| Fake engagement | Vysoké | Nikdy nekupovať ani krížovo nevymieňať lajky/follow v skupinách |
| Hudba/IP | Stredné | Vlastná hudba LaVide je OK; bez cudzích vodoznakov z iných platforiem |

## Ak príde neoprávnený strike
1. V aplikácii: Profil > Menu > Account status, otvoriť porušenie a dať Appeal, stručne a vecne (originálny obsah, vlastná hudba).
2. Strike po 90 dňoch expiruje, takže drž počet nízko a nepublikuj podobné veci znova pred vybavením odvolania.
3. Nevytvárať nový účet po bane (to je samostatné porušenie, hrozí ban aj nových účtov).
4. Viesť si interný záznam: účet, dátum, video, dôvod, výsledok (do strategy/audit).

## Odporúčané zmeny (zatiaľ NEIMPLEMENTOVANÉ, čakajú na kartu)
1. Pridať do generátora kontrolu duplicít captionov/hookov medzi účtami.
2. Rozptýliť časy postovania (jitter) a obmedziť na 1-3/deň/účet.
3. Zdokumentovať pravidlo "bez neoficiálnych botov, publikácia natívne/TikTok Studio".

## Zapracované (2026-12-16)
1. `bezpecnost.duplicity()` + `python bezpecnost.py kontrola`: hlási rovnaký popis/text na viacerých účtoch; test pre captions.csv. Bezpečné náhradné popisy sa vyberajú podľa videa (12 variantov), nie podľa poradia.
2. `schedule.jitter_min: 5` v config.yaml: čas každého videa sa posunie o ±5 min (deterministicky). Limit 3 videá/deň/účet už platil spolu s rozbehom zahriatia.
3. PRAVIDLO PUBLIKOVANIA: postuje sa len natívne v aplikácii TikTok / TikTok Studio alebo cez schválený plánovač (Buffer). Žiadne neoficiálne boty, emulátory ani automatizácia prihlásenia. API priame postovanie našich účtov nepoužívať.
