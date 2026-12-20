# Oprava výberu piesní v GUI

GUI načítava skladby cez samostatný lokálny endpoint `/api/piesne`, nezávisle od ostatných dát na hlavnej obrazovke.

## Očakávaná štruktúra

```text
songs/
  nazov-piesne/
    lyrics.txt
    audio.mp3   # alebo audio.wav, audio.m4a, audio.flac
    song.yaml   # voliteľne; title: Názov piesne
```

Cestu ku koreňovému priečinku je možné nastaviť v `config.yaml`:

```yaml
paths:
  songs: songs
```

Relatívna cesta sa vyhodnocuje vzhľadom na koreň projektu. Absolútna cesta je podporovaná tiež.

## Čo sa zobrazuje v zozname

- Pieseň s `lyrics.txt` aj audio súborom je pripravená na render.
- Pieseň, ktorej chýba text alebo audio, zostane viditeľná a dropdown uvedie, čo treba doplniť.
- Priečinky bez `lyrics.txt`, audio súboru alebo `song.yaml` sa ignorujú.
- Podporované audio prípony: MP3, WAV, M4A a FLAC. Fungujú aj vlastné názvy audio súborov.

Ak sa nenašla žiadna pieseň, GUI teraz vypíše presnú cestu, ktorú prehľadáva, a očakávanú štruktúru priečinkov. Testovacie a dávkové render tlačidlá zostanú vypnuté, kým nie je vybraná pripravená pieseň.
