"""Regressions for review-player audio, scaling, fullscreen and footage-tag voting UI."""
from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

import gui
import zabery


class ReviewPlayerTests(unittest.TestCase):
    def test_quick_review_player_is_muted_and_not_html_autoplay(self):
        match = re.search(r'<video\b([^>]*)\bid="rvv"([^>]*)>', gui.APP)
        self.assertIsNotNone(match)
        attrs = (match.group(1) + " " + match.group(2)).lower()
        self.assertIn("muted", attrs)
        self.assertIn("controls", attrs)
        self.assertNotIn("autoplay", attrs)

    def test_quick_review_requires_explicit_sound_toggle_and_stops_on_close(self):
        self.assertIn("muted:true", gui.APP)
        self.assertIn("function rvToggleMute()", gui.APP)
        self.assertIn("const RV_AUDIO_KEY='lavide.review.audio-enabled.v1'", gui.APP)
        self.assertIn("const RV_LEGACY_MUTE_KEY='lavide.review.muted.v1'", gui.APP)
        self.assertIn("localStorage.setItem(RV_AUDIO_KEY,String(!!enabled))", gui.APP)
        self.assertIn("function reviewAudioEnabled()", gui.APP)
        self.assertIn("muted:rvReadMute()", gui.APP)
        self.assertIn("function rvToggleMute()", gui.APP)
        self.assertIn("function rvToggleFullscreen()", gui.APP)
        self.assertIn("function rvContinue()", gui.APP)
        self.assertIn("Pozrieť video", gui.APP)
        self.assertIn("rv.muted=RV.muted;rv.defaultMuted=RV.muted", gui.APP)
        self.assertIn("document.addEventListener('visibilitychange'", gui.APP)
        self.assertNotIn("function rvRate()", gui.APP)
        self.assertIn("$('rvcnt').textContent=`Zostáva ${RV.q.length-RV.i}`", gui.APP)
        self.assertNotIn("function rvRate()", gui.APP)
        self.assertIn("$('rvcnt').textContent=`Zostáva ${RV.q.length-RV.i}`", gui.APP)

    def test_quick_review_tags_are_clickable_and_all_ten_are_keyboard_accessible(self):
        self.assertIn("onclick=\"rvTag(${i})\"", gui.APP)
        self.assertIn("aria-pressed=\"${RV.sel.has(n)}\"", gui.APP)
        self.assertIn("k==='0'?()=>rvTag(9)", gui.APP)
        self.assertIn("rvClearTags()", gui.APP)

    def test_review_and_export_cards_start_muted_and_preserve_aspect_ratio(self):
        self.assertIn('controls preload="metadata" playsinline muted', gui.APP)
        self.assertNotIn('onmouseenter="this.play()', gui.APP)
        self.assertIn("object-fit:contain", gui.APP)
        self.assertIn("position:absolute;inset:0;display:block;width:100%;height:100%", gui.APP)
        self.assertIn("addEventListener('volumechange'", gui.APP)
        self.assertIn('allowfullscreen', gui.APP)

    def test_footage_vote_page_has_real_tag_controls_and_safe_player(self):
        page = zabery.page_html().decode("utf-8")
        self.assertNotIn("__NIKY__", page)
        self.assertNotIn("__NIKY_LABELS__", page)
        self.assertIn('id="tagsearch"', page)
        self.assertIn('data-group="music"', page)
        self.assertIn('id="skip"', page)
        self.assertIn('id="reload"', page)
        self.assertIn("if(skip){seen.add(c.id);skipped++;done++", page)
        self.assertIn("const AUDIO_PREF_KEY='lavide.review.audio-enabled.v1'", page)
        self.assertIn("const LEGACY_AUDIO_PREF_KEY='lavide.footage-review.muted.v1'", page)
        self.assertIn("localStorage.getItem(AUDIO_PREF_KEY)", page)
        self.assertIn("function applyAudioPreference()", page)
        self.assertIn("addEventListener('volumechange'", page)
        self.assertIn("localStorage.setItem(AUDIO_PREF_KEY,String(!audioMuted))", page)
        self.assertIn("localStorage.setItem(LEGACY_AUDIO_PREF_KEY,String(audioMuted))", page)
        self.assertIn("v.onloadedmetadata=()=>{applyAudioPreference()", page)
        self.assertNotIn('id="rate"', page)
        self.assertNotIn("function rate()", page)
        self.assertNotIn('id="rate"', page)
        self.assertNotIn("function rate()", page)
        self.assertNotIn("if(skip){q.push(c)", page)
        self.assertIn('id="fullscreen"', page)
        self.assertIn('<video id="v" autoplay muted', page)
        self.assertIn("object-fit:contain", page)
        self.assertIn("document.hasFocus()", page)
        self.assertIn("cur.niky=[...sel].join(',')", page)

    def test_sound_preference_syncs_all_review_surfaces(self):
        self.assertIn("document.querySelectorAll('.video-card-player').forEach(v=>{v.muted=muted;v.defaultMuted=muted})", gui.APP)
        self.assertIn("if(RV&&RV.open){RV.muted=muted", gui.APP)
        self.assertIn("if(w&&w.setAudioMuted)w.setAudioMuted(muted,false)", gui.APP)
        self.assertIn("window.addEventListener('storage'", zabery.page_html().decode("utf-8"))
        self.assertIn("audioMuted=shared!==null?shared!=='true':localStorage.getItem(LEGACY_AUDIO_PREF_KEY)!=='false'", zabery.page_html().decode("utf-8"))

    def test_navigation_pauses_all_review_media_and_closes_video_modal(self):
        self.assertIn("const changed=curTab!==t;if(changed){document.querySelectorAll('video,audio').forEach(v=>v.pause())", gui.APP)
        self.assertIn("if(t!=='videa'&&typeof RV!=='undefined'&&RV.open)rvClose()", gui.APP)
        self.assertIn("if(!videos){document.querySelectorAll('.video-card-player').forEach(v=>v.pause())", gui.APP)

    def test_footage_vote_pauses_when_hidden_and_resumes_when_reopened(self):
        self.assertIn("if(w&&w.pauseForParentReview)w.pauseForParentReview()", gui.APP)
        self.assertIn("w.resumeQueueFromParent)w.resumeQueueFromParent()", gui.APP)
        self.assertIn("else if(w&&w.resumeForParentReview)w.resumeForParentReview()", gui.APP)
        self.assertIn("$('zf').addEventListener('load'", gui.APP)
        page = zabery.page_html().decode("utf-8")
        self.assertIn("function pauseForParentReview()", page)
        self.assertIn("function resumeForParentReview()", page)
        self.assertIn("function resumeQueueFromParent(){parentPaused=false;load()}", page)
        self.assertIn("let parentPaused=false", page)
        self.assertIn("if(!parentPaused&&!document.hidden&&document.hasFocus())v.play()", page)
        self.assertIn("v.play().catch(()=>{$('info').textContent='Prehrávanie sa nepodarilo obnoviť.", page)

    def test_review_error_message_does_not_reference_removed_rate_element(self):
        self.assertNotIn("$('rate').textContent", gui.APP)
        self.assertNotIn("$('rate').textContent", zabery.page_html().decode("utf-8"))
        self.assertIn("Uloženie hlasu zlyhalo", zabery.page_html().decode("utf-8"))

    def test_embedded_javascript_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je nainštalovaný")
        for name, html in (("gui", gui.APP), ("shots", zabery.page_html().decode("utf-8"))):
            for i, js in enumerate(re.findall(r"<script>(.*?)</script>", html, re.S)):
                with self.subTest(page=name, script=i):
                    import tempfile
                    with tempfile.TemporaryDirectory() as td:
                        f = Path(td) / "check.js"
                        f.write_text(js, encoding="utf-8")
                        result = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
                        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
