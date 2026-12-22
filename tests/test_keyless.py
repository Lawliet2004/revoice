import io
import json
import queue
import threading
import unittest
from unittest.mock import patch, Mock

from revoice_app import agy, google_auth, speech


class KeylessTests(unittest.TestCase):
    @patch("revoice_app.agy.executable", return_value="/test/agy")
    @patch("revoice_app.agy.subprocess.run")
    def test_existing_and_new_login(self, run, executable):
        for existing in (True, False):
            run.reset_mock()
            run.side_effect = [Mock(returncode=int(not existing)), Mock(returncode=0)]
            self.assertEqual(agy.login(), {"provider": "agy", "agy_connected": True})
            self.assertEqual(run.call_count, 1 if existing else 2)
            self.assertEqual(run.call_args_list[0].args[0][-1], "--status")

    def exchange(self, updates, stop="end_turn", cancel=False):
        messages = queue.Queue()
        messages.put({"id": 1, "result": {"agentCapabilities": {"promptCapabilities": {"audio": True}}}})
        messages.put({"id": 2, "result": {"sessionId": "s"}})
        for kind, text in updates:
            messages.put({"method": "session/update", "params": {"sessionId": "s", "update": {
                "sessionUpdate": kind, "content": {"type": "text", "text": text}}}})
        messages.put({"id": 3, "result": {"stopReason": stop}})
        stream = io.BytesIO()
        event = threading.Event()
        if cancel:
            event.set()
        text = agy.exchange(stream, messages, "/tmp", "Transcribe", "YWJj", event)
        request = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(request["params"]["prompt"][1],
                         {"type": "audio", "mimeType": "audio/wav", "data": "YWJj"})
        return text

    def test_acp_transcript(self):
        self.assertEqual(self.exchange([("agent_thought_chunk", "hidden"),
                                        ("agent_message_chunk", "Hello"),
                                        ("agent_message_chunk", " there")]), "Hello there")

    def test_interrupted_or_unsafe_result(self):
        with self.assertRaises(speech.Cancelled):
            self.exchange([], cancel=True)
        with self.assertRaises(speech.SpeechError):
            self.exchange([], stop="max_tokens")
        with self.assertRaises(speech.SpeechError):
            self.exchange([("tool_call", "")])

    @patch("revoice_app.google_auth.run", side_effect=["", "alice@example.org", "initial", "first", "second"])
    @patch("revoice_app.polish._post_json")
    def test_google_oauth(self, post, run):
        settings = google_auth.login("voice-project")
        self.assertNotIn("initial", str(settings))
        identity = google_auth.selected(settings)
        post.return_value = 200, json.dumps({"candidates": [
            {"finishReason": "STOP", "content": {"parts": [{"text": "Hello"}]}}]})
        for token in ("first", "second"):
            self.assertEqual(speech.gemini_dictate(b"\x00\x20"*16000, identity, "", "natural"), "Hello")
            headers = post.call_args.args[2]
            self.assertEqual(headers["Authorization"], "Bearer " + token)
            self.assertEqual(headers["x-goog-user-project"], "voice-project")
            self.assertNotIn("x-goog-api-key", headers)

    def test_bad_project(self):
        with self.assertRaises(ValueError):
            google_auth.login("not a project")
