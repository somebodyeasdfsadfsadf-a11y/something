# Beat alignment in LaVide

The beat editor is in **Vytvárať videá → Audio & beat alignment**. It works locally; it does not call an AI API or send audio over the network.

## Recommended workflow

1. Select a song and expand **Audio & beat alignment**.
2. Play the audio and listen for the first real beat of the main groove. Do not anchor the grid at time zero when the track starts with an intro.
3. Enter a known BPM, or click **Odhadnúť BPM** for a local tempo suggestion. The auto detector estimates tempo only; it deliberately does not decide which transient is the first downbeat.
4. Seek to the first real beat on the waveform/audio controls and click **Nastaviť na pozícii prehrávania**. Use **−10 ms / +10 ms** for fine adjustment. The blue grid previews the resulting beat positions; if the first beat is empty, the blue grid stays hidden rather than pretending that beat zero is correct.
5. For tracks with tempo changes or irregular timing, play the song and press **B** on each beat (or use **Pridať presný beat marker**). Orange lines are manual markers. The marker list can remove individual points; **Späť marker** undoes the most recently added point.
6. Click **Uložiť rytmus**. Settings are written to `songs/<song-id>/song.yaml` and are kept with the song.

## How rendering uses the saved settings

For each selected song excerpt, the renderer uses the first available source in this order:

1. At least three manual beat markers inside the excerpt.
2. BPM plus the saved first-real-beat anchor (`prvy_doch_s`). The grid is never extrapolated backwards into the intro.
3. Local onset-based automatic detection on the excerpt.
4. If detection is unavailable, the existing deterministic fixed-spacing cut plan is used.

The manual marker timestamps are absolute seconds from the beginning of the full song. BPM and first-beat settings are also in full-song time. This allows different excerpts from the same track to share one alignment.

## Notes and limitations

- Automatic BPM is a suggestion, not a guarantee. The current automatic search targets roughly 70–170 BPM and can confuse half-time and double-time interpretations, especially on sparse or syncopated music. The manual BPM field accepts 30–240 BPM. If the suggested BPM sounds wrong or the track is outside the detector range, enter the known BPM manually or use tap-tempo.
- The first real beat is a separate setting from BPM. A correct BPM with a wrong first-beat anchor still produces visibly shifted cuts.
- Manual markers take priority when enough markers fall inside the excerpt.
- Audio files may use descriptive filenames; the editor and renderer now use the same song-audio lookup rules.
- The waveform is a visual aid for navigation. For precise placement, play/pause near the beat, set the playhead anchor, then nudge in 10 ms increments if needed.
- This is a beat-alignment tool, not yet the planned visual multi-track video editor.

## Audible beat preview and timing readout

The beat editor also provides a local Web Audio metronome for checking whether the grid is actually aligned by ear:

- **Počuť metronóm počas prehrávania** enables/disables clicks layered over the selected song. It is off by default; it does not change or get mixed into the rendered export.
- **Test klik** plays a single accent click so the user can check the output device and volume before starting playback.
- The first beat in each 4-beat bar uses a higher-pitched accent; the other beats use a lower click.
- The volume slider changes only the metronome click volume.
- With BPM + first-beat anchor, clicks follow the regular grid. With at least three saved manual markers, clicks follow those exact marker times (the same manual-marker priority used by the renderer).
- The live readout shows the current song position to milliseconds, bar/beat position, the next beat timestamp, and the interval in seconds.
- The waveform now has a time ruler. Beat lines are no longer only visual marks on an unlabelled waveform.

To calibrate a track with an intro: estimate/set BPM, place the playhead on the first real beat after the intro, click **Nastaviť na pozícii prehrávania**, enable the metronome, and replay the section. Nudge the anchor by 10 ms until the click aligns with the music. Save only after it sounds correct.
