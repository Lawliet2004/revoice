import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from revoice_app import config, polish, speech


class PolishTests(unittest.TestCase):
    def setUp(self):
        self.settings = dict(config.DEFAULTS, polish_enabled=True)
        self.raw = "buy um eggs and bread"
        self.edited = "- Eggs\n- Bread"
        opener = patch.object(polish.urllib.request, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        self.respond("stop", self.edited)

    def respond(self, reason, content):
        choice = {"finish_reason": reason, "message": {"content": content}}
        self.open.return_value = io.BytesIO(json.dumps({"choices": [choice]}).encode())

    def test_gemini_request(self):
        self.assertEqual(polish.attempt(self.raw, self.settings, "test"), (self.edited, ""))
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test")
        body = json.loads(request.data)
        self.assertEqual(body["model"], "gemini-3.5-flash-lite")
        self.assertEqual(body["reasoning_effort"], "minimal")
        self.assertEqual(body["messages"], [{"role": "system", "content": polish.PROMPT},
                                            {"role": "user", "content": self.raw}])

    def test_custom_endpoint_prompt_and_auto_effort(self):
        self.settings.update(polish_provider="custom", polish_url="https://example.org/v1/",
                             polish_prompt="Fix punctuation", polish_model="editor", polish_effort="auto")
        polish.edit(self.raw, self.settings, "test")
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.org/v1/chat/completions")
        body = json.loads(request.data)
        self.assertEqual(body["messages"][0]["content"], "Fix punctuation")
        self.assertEqual(body["model"], "editor")
        self.assertNotIn("reasoning_effort", body)

    def test_no_reasoning_is_forwarded(self):
        self.settings.update(polish_effort="none")
        polish.edit(self.raw, self.settings, "test")
        self.assertEqual(json.loads(self.open.call_args.args[0].data)["reasoning_effort"], "none")

    def test_invalid_endpoint_or_effort_does_not_send(self):
        self.settings.update(polish_effort="invalid")
        self.assertRaises(ValueError, polish.edit, self.raw, self.settings, "test")
        for url in ("http://example.org", "https://user@example.org", "https://example.org?q=x"):
            self.settings.update(polish_provider="custom", polish_url=url)
            self.assertRaises(ValueError, polish.edit, self.raw, self.settings, "test")
        self.open.assert_not_called()

    def test_incomplete_or_blocked_output_keeps_original(self):
        for reason, content in (("length", "half"), ("stop", ""), ("content_filter", None), ("stop", "a\0b")):
            self.respond(reason, content)
            self.assertEqual(polish.attempt(self.raw, self.settings, "test")[0], self.raw)

    def test_errors_keep_original(self):
        for error in (TimeoutError(), HTTPError("url", 429, "Too many requests", {}, None)):
            self.open.side_effect = error
            result, warning = polish.attempt(self.raw, self.settings, "test")
            self.assertEqual(result, self.raw)
            self.assertTrue(warning)

    def test_recording_uses_one_final_edit_after_dictionary(self):
        emit = Mock()
        self.settings.update(dictionary={"bread": "toast"})
        recording = speech.Recording(self.settings, "speech-key", emit)
        with patch.object(speech, "codex_dictate", return_value=self.raw), patch.object(
                polish, "credential", return_value="polish-key"):
            recording.transcribe()
        self.open.assert_called_once()
        self.assertEqual(json.loads(self.open.call_args.args[0].data)["messages"][1]["content"], "buy um eggs and toast")
        emit.assert_called_with("result", self.edited, 0, "buy um eggs and toast", "")

    def test_disabled_and_cancelled(self):
        emit = Mock()
        recording = speech.Recording(config.DEFAULTS, "speech-key", emit)
        with patch.object(speech, "codex_dictate", return_value=self.raw):
            recording.transcribe()
            emit.assert_called_once_with("result", self.raw, 0)
            recording.settings.update(polish_enabled=True)
            with patch.object(polish, "credential", side_effect=lambda _: recording.cancelled.set() or "test"):
                recording.transcribe()
        self.open.assert_not_called()
        emit.assert_called_with("polishing")

    @unittest.skipIf(polish.os.name == "nt", "Linux desktop keyring")
    def test_key_is_scoped_to_endpoint_and_sent_only_on_stdin(self):
        with patch.object(polish.subprocess, "run", return_value=Mock(returncode=0, stdout="")) as run:
            polish.prepare(self.settings, "private-key")
            args, kwargs = run.call_args
            self.assertNotIn("private-key", args[0])
            self.assertEqual(kwargs["input"], "private-key")
            self.assertIn(polish.endpoint(self.settings), args[0])
            self.settings.update(polish_provider="custom", polish_url="https://example.org/v1")
            polish.credential(self.settings)
            self.assertIn("https://example.org/v1", run.call_args.args[0])
            self.assertNotIn("private-key", str(self.settings))

    def test_history_round_trip_and_opt_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = Path(tmp) / "settings", Path(tmp) / "history"
            store = config.Store(*paths)
            store.update(self.settings)
            store.add(self.edited, 1, original=self.raw)
            store = config.Store(*paths)
            self.assertTrue(store.settings["polish_enabled"])
            self.assertEqual(store.history[0]["original"], self.raw)
            store.set("save_history", False)
            store.add("private", 1, original="private raw")
            self.assertNotIn("private", paths[1].read_text())

    def test_cancelled_or_empty_skips_keyring_and_network(self):
        import threading
        cancelled = threading.Event()
        cancelled.set()
        with patch.object(polish, "credential") as cred:
            self.assertEqual(polish.attempt("some text", self.settings, cancelled=cancelled), ("some text", ""))
            self.assertEqual(polish.attempt("   ", self.settings), ("", ""))
            self.assertEqual(polish.edit("some text", self.settings, cancelled=cancelled), "some text")
            self.assertEqual(polish.edit("   ", self.settings), "")
            cred.assert_not_called()
            self.open.assert_not_called()

    def test_silent_captured_recording_skips_codex_and_polish(self):
        emit = Mock()
        recording = speech.Recording(self.settings, "speech-key", emit)
        silent_pcm = b"\x00\x00" * (speech.CHUNK // 2)

        class SilentStream:
            def __init__(self):
                self.reads = 0

            def read(self, _size):
                self.reads += 1
                if self.reads <= 2:
                    return silent_pcm
                recording.stopping.set()
                return b""

            def close(self):
                pass

        class SilentProc:
            def __init__(self):
                self.stdout = SilentStream()
                self._done = False

            def poll(self):
                return 0 if self._done else None

            def terminate(self):
                self._done = True

            def wait(self, timeout=None):
                self._done = True
                return 0

        recording.process = SilentProc()
        recording.capture()
        with patch.object(speech, "codex_dictate") as codex, patch.object(polish, "credential") as cred:
            recording.transcribe()
            codex.assert_not_called()
            cred.assert_not_called()
            self.open.assert_not_called()
        emit.assert_any_call("error", "No speech was detected.")

    def test_punctuation_only_transcript_skips_polish(self):
        emit = Mock()
        recording = speech.Recording(self.settings, "speech-key", emit)
        with patch.object(speech, "codex_dictate", return_value="..."), patch.object(polish, "credential") as cred:
            recording.transcribe()
            cred.assert_not_called()
            self.open.assert_not_called()
        emit.assert_called_once_with("result", "...", 0)
