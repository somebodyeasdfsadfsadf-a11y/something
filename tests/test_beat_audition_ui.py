"""Regression tests for the audible beat-alignment preview controls."""
from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "gui.py"


def _function_source(source: str, name: str) -> str:
    marker = f"function {name}("
    start = source.find(marker)
    if start < 0:
        raise AssertionError(f"Missing JavaScript function: {name}")
    brace = source.find("{", start)
    depth = 0
    quote = None
    escaped = False
    template = False
    for i in range(brace, len(source)):
        ch = source[i]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start:i + 1]
    raise AssertionError(f"Could not parse JavaScript function: {name}")


class BeatAuditionMarkupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = GUI.read_text(encoding="utf-8")

    def test_metronome_controls_are_present_and_explicit(self):
        for token in (
            'id="beat-metro-toggle"',
            'id="beat-metro-volume"',
            'onclick="beatMetroTestClick()"',
            'id="beat-live-time"',
            'id="beat-live-beat"',
            'id="beat-live-next"',
        ):
            self.assertIn(token, self.source)

    def test_waveform_includes_a_real_time_ruler(self):
        self.assertIn("const choices=[2,5,10,15,20,30,60,120,300]", self.source)
        self.assertIn("beatFmtPrecise(t)", self.source)
        self.assertIn("Ďalší beat:", self.source)

    def test_audio_events_start_and_stop_metronome(self):
        self.assertIn("audio.onplay=beatMetroStart", self.source)
        self.assertIn("audio.onpause=beatMetroStop", self.source)
        self.assertIn("audio.onseeking=()=>{beatMetroReset();beatMetroCancelPending()}", self.source)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_beat_source_and_next_manual_marker_logic(self):
        f1 = _function_source(self.source, "beatSource")
        f2 = _function_source(self.source, "beatMetroFindStart")
        js = f'''
const assert = require('node:assert/strict');
const fields = {{
  'beat-bpm': {{value: '120'}},
  'beat-first': {{value: '4.000'}}
}};
function $(id) {{ return fields[id] || null; }}
let BEAT_EDITOR = {{markers: []}};
{f1}
{f2}
let src = beatSource();
assert.equal(src.type, 'bpm');
assert.equal(src.bpm, 120);
assert.equal(src.period, 0.5);
assert.equal(beatMetroFindStart(src, 4.2), 1);
BEAT_EDITOR.markers = [1.0, 1.5, 2.0, 2.5];
src = beatSource();
assert.equal(src.type, 'manual');
assert.equal(beatMetroFindStart(src, 1.6), 2);
console.log('beat audition logic OK');
'''
        result = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("beat audition logic OK", result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_metronome_scheduler_ticks_anchor_and_accents_downbeat(self):
        names = ["beatSource", "beatMetroFindStart", "beatMetroTick"]
        functions = "\n".join(_function_source(self.source, name) for name in names)
        js = f'''
const assert = require('node:assert/strict');
const fields = {{ 'beat-bpm': {{value:'120'}}, 'beat-first': {{value:'4.000'}} }};
const audio = {{currentTime:4, playbackRate:1, paused:false}};
function $(id) {{ return id==='beat-audio' ? audio : (fields[id]||null); }}
let BEAT_EDITOR = {{markers:[]}};
let BEAT_METRO = {{enabled:true,ctx:{{currentTime:10,state:'running'}},nextIndex:null,lastAudioTime:null,lastWallTime:null}};
let clock = 1000;
const performance = {{now:()=>clock}};
const clicks=[];
function beatMetroPlayClick(when,accent) {{ clicks.push({{when,accent}}); }}
function beatUpdateReadout() {{}}
function beatMetroCancelPending() {{}}
{functions}
beatMetroTick();
assert.equal(clicks.length,1);
assert.equal(clicks[0].accent,true);
assert.equal(BEAT_METRO.nextIndex,1);
BEAT_METRO.ctx.currentTime=10.5; audio.currentTime=4.5; clock=1500;
beatMetroTick();
assert.equal(clicks.length,2);
assert.equal(clicks[1].accent,false);
assert.ok(Math.abs(clicks[1].when-10.5)<0.001);
console.log('metronome scheduler OK');
'''
        result = subprocess.run([shutil.which("node"), "-e", js], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("metronome scheduler OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
