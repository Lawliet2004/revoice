import threading
import unittest
from unittest.mock import patch, AsyncMock

from revoice_app import gemini_web as web, speech
from revoice_app.config import DEFAULTS

AUDIO = b"\x00\x20" * 16000


class GeminiWebTests(unittest.TestCase):
    def test_complete_transcript(self):
        self.assertEqual(web.extract("RV123\nFront, center, rear, right.\nRV123", "RV123"),
                         "Front, center, rear, right.")
        self.assertEqual(web.extract("RV123\n<silence>\nRV123", "RV123"), "")

    def test_reject_incomplete_wrong_and_unmarked_responses(self):
        for text in ("Quota reached", "RV123\nPartial", "RV456\nOther\nRV456", "RV123\0RV123"):
            with self.assertRaises(ValueError):
                web.extract(text, "RV123")

    @patch("revoice_app.gemini_web.run", new_callable=AsyncMock, return_value="Example")
    def test_dispatch(self, run):
        events = []
        rec = speech.Recording(dict(DEFAULTS, provider="gemini_web", gemini_mode="verbatim"),
                               "chrome", lambda *event: events.append(event))
        rec.audio.put(AUDIO)
        rec.audio.put(None)
        rec.transcribe()
        self.assertEqual(events[-1][:2], ("result", "Example"))
        wav, prompt, cancel = run.call_args.args
        self.assertTrue(wav.startswith(b"RIFF") and wav.endswith(AUDIO))
        self.assertIn("every spoken word", prompt)
        self.assertIs(cancel, rec.cancelled)

    @patch("revoice_app.gemini_web.run")
    def test_cancel_and_silence(self, run):
        event = threading.Event()
        self.assertEqual(web.dictate(bytes(len(AUDIO)), "", "natural", event), "")
        event.set()
        with self.assertRaises(speech.Cancelled):
            web.dictate(AUDIO, "", "natural", event)
        run.assert_not_called()
