import http.client
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from revoice_app import config, polish, speech


class PolishTests(unittest.TestCase):
    def setUp(self):
        polish.clear_cache()
        polish.close_connections()
        self.addCleanup(polish.clear_cache)
        self.addCleanup(polish.close_connections)
        self.settings = dict(config.DEFAULTS, polish_enabled=True)
        self.raw = "buy um eggs and bread"
        self.edited = "- Eggs\n- Bread"
        post = patch.object(polish, "_post_json")
        self.post = post.start()
        self.addCleanup(post.stop)
        self.respond("stop", self.edited)

    def respond(self, reason, content, status=200):
        choice = {"finish_reason": reason, "message": {"content": content}}
        self.post.return_value = (status, json.dumps({"choices": [choice]}).encode())

    def test_gemini_request(self):
        self.assertEqual(polish.attempt(self.raw, self.settings, "test"), (self.edited, ""))
        url, payload, headers = self.post.call_args.args[:3]
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer test")
        body = json.loads(payload)
        self.assertEqual(body["model"], "gemini-3.5-flash-lite")
        self.assertEqual(body["reasoning_effort"], "minimal")
        self.assertEqual(body["messages"], [{"role": "system", "content": polish.PROMPT},
                                            {"role": "user", "content": self.raw}])

    def test_custom_endpoint_prompt_and_auto_effort(self):
        self.settings.update(polish_provider="custom", polish_url="https://example.org/v1/",
                             polish_prompt="Fix punctuation", polish_model="editor", polish_effort="auto")
        polish.edit(self.raw, self.settings, "test")
        url, payload = self.post.call_args.args[:2]
        self.assertEqual(url, "https://example.org/v1/chat/completions")
        body = json.loads(payload)
        self.assertEqual(body["messages"][0]["content"], "Fix punctuation")
        self.assertEqual(body["model"], "editor")
        self.assertNotIn("reasoning_effort", body)

    def test_no_reasoning_is_forwarded(self):
        self.settings.update(polish_effort="none")
        polish.edit(self.raw, self.settings, "test")
        self.assertEqual(json.loads(self.post.call_args.args[1])["reasoning_effort"], "none")

    def test_invalid_endpoint_or_effort_does_not_send(self):
        self.settings.update(polish_effort="invalid")
        self.assertRaises(ValueError, polish.edit, self.raw, self.settings, "test")
        for url in ("http://example.org", "https://user@example.org", "https://example.org?q=x"):
            self.settings.update(polish_provider="custom", polish_url=url)
            self.assertRaises(ValueError, polish.edit, self.raw, self.settings, "test")
        self.post.assert_not_called()

    def test_incomplete_or_blocked_output_keeps_original(self):
        for reason, content in (("length", "half"), ("stop", ""), ("content_filter", None), ("stop", "a\0b")):
            self.respond(reason, content)
            self.assertEqual(polish.attempt(self.raw, self.settings, "test")[0], self.raw)

    def test_redirects_are_never_followed(self):
        self.respond("stop", self.edited, status=302)
        result, warning = polish.attempt(self.raw, self.settings, "test")
        self.assertEqual(result, self.raw)
        self.assertTrue(warning)

    def test_errors_keep_original(self):
        self.post.side_effect = TimeoutError()
        result, warning = polish.attempt(self.raw, self.settings, "test")
        self.assertEqual(result, self.raw)
        self.assertTrue(warning)
        self.post.side_effect = None
        self.post.return_value = (429, b"{}")
        result, warning = polish.attempt(self.raw, self.settings, "test")
        self.assertEqual(result, self.raw)
        self.assertIn("429", warning)

    def test_recording_uses_one_final_edit_after_dictionary(self):
        emit = Mock()
        self.settings.update(dictionary={"bread": "toast"})
        recording = speech.Recording(self.settings, "speech-key", emit)
        with patch.object(speech, "codex_dictate", return_value=self.raw), patch.object(
                polish, "credential", return_value="polish-key"):
            recording.transcribe()
        self.post.assert_called_once()
        self.assertEqual(json.loads(self.post.call_args.args[1])["messages"][1]["content"], "buy um eggs and toast")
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
        self.post.assert_not_called()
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

    @unittest.skipIf(polish.os.name == "nt", "Linux desktop keyring")
    def test_credential_is_cached_and_invalidated_on_clear(self):
        with patch.object(polish.subprocess, "run", return_value=Mock(returncode=0, stdout="cached-secret\n")) as run:
            self.assertEqual(polish.credential(self.settings), "cached-secret")
            self.assertEqual(polish.credential(self.settings), "cached-secret")
            run.assert_called_once()
            polish.credential(self.settings, "")
            self.assertEqual(run.call_count, 2)
            polish.credential(self.settings)
            self.assertEqual(run.call_count, 3)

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
            self.post.assert_not_called()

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
            self.post.assert_not_called()
        emit.assert_any_call("error", "No speech was detected.")

    def test_punctuation_only_transcript_skips_polish(self):
        emit = Mock()
        recording = speech.Recording(self.settings, "speech-key", emit)
        with patch.object(speech, "codex_dictate", return_value="..."), patch.object(polish, "credential") as cred:
            recording.transcribe()
            cred.assert_not_called()
            self.post.assert_not_called()
        emit.assert_called_once_with("result", "...", 0)


class PolishConnectionPoolTests(unittest.TestCase):
    def setUp(self):
        polish.clear_cache()
        polish.close_connections()
        self.addCleanup(polish.clear_cache)
        self.addCleanup(polish.close_connections)

    def _fake_connection(self, fail_first=False):
        class FakeSock:
            def settimeout(self, _timeout):
                pass

        class FakeResponse:
            def __init__(self, body):
                self.status = 200
                self.will_close = False
                self._body = body

            def read(self, _limit):
                return self._body

            def getheader(self, _name, default=""):
                return default

        class FakeConn:
            instances = []

            def __init__(self, host, port, timeout=20, context=None):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.sock = None
                self.requests = 0
                self.closed = False
                self._fail_next = fail_first and len(FakeConn.instances) == 0
                FakeConn.instances.append(self)

            def connect(self):
                self.sock = FakeSock()

            def request(self, _method, _path, body=b"", headers=None):
                if self.sock is None:
                    self.connect()
                self.requests += 1
                if self._fail_next and self.requests > 1:
                    self._fail_next = False
                    raise http.client.RemoteDisconnected("peer closed")

            def getresponse(self):
                return FakeResponse(b'{"choices":[{"finish_reason":"stop","message":{"content":"Done."}}]}')

            def close(self):
                self.closed = True
                self.sock = None

        return FakeConn

    def test_connection_is_reused_across_requests(self):
        fake = self._fake_connection()
        url = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        with patch.object(polish.http.client, "HTTPSConnection", fake):
            self.assertEqual(polish._post_json(url, b"{}", {})[0], 200)
            self.assertEqual(polish._post_json(url, b"{}", {})[0], 200)
        self.assertEqual(len(fake.instances), 1)
        self.assertEqual(fake.instances[0].requests, 2)

    def test_stale_pooled_connection_retries_once_transparently(self):
        fake = self._fake_connection(fail_first=True)
        url = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        with patch.object(polish.http.client, "HTTPSConnection", fake):
            self.assertEqual(polish._post_json(url, b"{}", {})[0], 200)
            self.assertEqual(polish._post_json(url, b"{}", {})[0], 200)
        self.assertEqual(len(fake.instances), 2)
        self.assertTrue(fake.instances[0].closed)
        self.assertEqual(fake.instances[1].requests, 1)

    def test_warm_preconnects_and_is_reused_by_edit(self):
        fake = self._fake_connection()
        settings = dict(config.DEFAULTS, polish_enabled=True)
        with patch.object(polish.http.client, "HTTPSConnection", fake), patch.object(
                polish, "credential", return_value="warm-key"):
            polish.warm(settings)
            self.assertEqual(len(fake.instances), 1)
            self.assertIsNotNone(fake.instances[0].sock)
            self.assertEqual(polish.edit("hello", settings), "Done.")
        self.assertEqual(len(fake.instances), 1)
        self.assertEqual(fake.instances[0].requests, 1)
