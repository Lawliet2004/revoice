"""The listening pill page offers four motions and a live transcript sheet."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "revoice_app" / "web"


class PillMotionTests(unittest.TestCase):
    def test_pill_page_has_four_motions_and_a_transcript(self):
        html = (WEB / "pill.html").read_text(encoding="utf-8")
        css = (WEB / "pill.css").read_text(encoding="utf-8")
        host = (ROOT / "revoice_app" / "webview.py").read_text(encoding="utf-8")
        styles = host.split("for name in", 1)[1]
        self.assertLess(styles.index("adapter.css"), styles.index("pill.css"))
        self.assertIn("window.renderState", html)
        for name in ("bars", "ribbon", "ink", "dots"):
            self.assertIn(name, html)
            self.assertIn(f".motion-{name}", css)
        self.assertIn("motion-bars", html)
        self.assertIn("motion-ribbon", html)
        self.assertIn("motion-ink", html)
        self.assertIn("motion-dots", html)
        self.assertIn("pill-text", html)
        self.assertIn('data-live="true"', css)
        self.assertIn('data-size="regular"', css)
        self.assertIn('data-size="large"', css)
        self.assertIn('data-paper="true"', css)
        self.assertIn("reduce-motion", css)
        self.assertNotIn("pill-dot", html)
        self.assertNotIn(".pill-dot", css)
        home_html = (WEB / "home.html").read_text(encoding="utf-8")
        self.assertNotIn("<select", home_html)
        self.assertIn("language-menu", home_html)

    def test_pill_keeps_animating_while_processing(self):
        html = (WEB / "pill.html").read_text(encoding="utf-8")
        css = (WEB / "pill.css").read_text(encoding="utf-8")
        self.assertIn("const processing = state.active && !state.listening;", html)
        self.assertIn("if (state.active && !reduced()) startLoop();", html)
        self.assertNotIn("if (state.listening && state.active) startLoop();", html)
        self.assertNotIn("opacity: 0.44;", css)
