import base64
import json
import unittest
from unittest.mock import patch

from revoice_app import speech
from revoice_app.config import DEFAULTS

AUDIO = b"\x00\x10" * speech.RATE


def response(reason="STOP"):
    parts = [{"thought": True, "text": "internal"}, {"text": "Hello"}]
    return 200, json.dumps({"candidates": [{"finishReason": reason, "content": {"parts": parts}}]})


class GeminiTests(unittest.TestCase):
    @patch("revoice_app.polish._post_json", return_value=response())
    def test_dictation(self, post):
        events = []
        settings = dict(DEFAULTS, provider="gemini", language="hi", dictionary={"Hello": "Hi"})
        recording = speech.Recording(settings, "fake-key", lambda *event: events.append(event))
        recording.audio.put(AUDIO)
        recording.audio.put(None)
        recording.transcribe()
        self.assertEqual(events[-1][:2], ("result", "Hi"))
        url, body, headers = post.call_args.args
        self.assertNotIn("fake-key", url)
        self.assertEqual(headers["x-goog-api-key"], "fake-key")
        prompt, data = json.loads(body)["contents"][0]["parts"]
        self.assertIn("hint: hi", prompt["text"])
        self.assertTrue(base64.b64decode(data["inlineData"]["data"]).endswith(AUDIO))

    @patch("revoice_app.polish._post_json")
    def test_incomplete_and_invalid_responses(self, post):
        for result in [response("MAX_TOKENS"), (429, b""), (200, b"{}"), (403, b"")]:
            post.return_value = result
            with self.assertRaises(speech.SpeechError):
                speech.gemini_dictate(AUDIO, "key", "", "natural")

    @patch("revoice_app.polish._post_json")
    def test_silence(self, post):
        self.assertEqual(speech.gemini_dictate(bytes(len(AUDIO)), "key", "", "natural"), "")
        post.assert_not_called()

    @patch("revoice_app.polish.subprocess.run", side_effect=FileNotFoundError)
    def test_session_key_without_secret_tool(self, run):
        from revoice_app import polish
        with patch.dict(polish._SESSION_KEYS, clear=True), patch.dict(polish._KEY_CACHE, clear=True):
            polish.gemini_key("test")
            self.assertEqual(polish.gemini_key(), "test")
            self.assertEqual(polish.credential({"polish_provider": "groq"}), "")
            polish.gemini_key("")
            self.assertEqual(polish.gemini_key(), "")

    @patch("revoice_app.polish._post_json", side_effect=[response(), (429, b"")])
    def test_recover_completed_segment(self, post):
        events = []
        recording = speech.Recording(dict(DEFAULTS, provider="gemini"), "test",
                                     lambda *event: events.append(event))
        recording.audio.put(AUDIO)
        recording.audio.put(AUDIO)
        recording.audio.put(None)
        with patch.object(speech, "SEGMENT_BYTES", len(AUDIO)):
            recording.transcribe()
        self.assertEqual(events[-1][0], "error")
        self.assertEqual(events[-1][2], "Hello")
