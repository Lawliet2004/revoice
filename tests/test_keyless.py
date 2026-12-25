import io
import json
import queue
import threading
import unittest
from unittest.mock import patch, Mock

from revoice_app import agy, speech


class KeylessTests(unittest.TestCase):
    @patch("revoice_app.agy.executable", return_value="/test/agy")
    @patch("revoice_app.agy.subprocess.run")
    @patch("revoice_app.agy.time.sleep")
    @patch("revoice_app.agy.terminal_command", return_value=["terminal", "agy", "login"])
    @patch("revoice_app.agy.subprocess.Popen")
    def test_existing_and_new_login(self, popen, terminal, sleep, run, executable):
        for existing in (True, False):
            run.reset_mock()
            popen.reset_mock()
            run.side_effect = [Mock(returncode=int(not existing)), Mock(returncode=0)]
            self.assertEqual(agy.login(), {"provider": "agy", "agy_connected": True})
            self.assertEqual(popen.called, not existing)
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

    def test_credit_warning_never_becomes_transcript(self):
        with self.assertRaisesRegex(speech.SpeechError, "usage limit"):
            self.exchange([("agent_message_chunk", "⚠ Your AI credits balance is too low to continue.")])

    @patch("revoice_app.agy.executable", return_value="/test/agy")
    @patch("revoice_app.agy.subprocess.run")
    def test_usage_display(self, run, executable):
        run.return_value = Mock(stdout="Gemini Models\tWeekly Limit Remaining\t0%\t2026-12-24T20:34:22Z", stderr="")
        self.assertIn("weekly limit reached", agy.quota_note())
        run.return_value = Mock(stdout="unavailable", stderr="")
        self.assertEqual(agy.quota_note(), "")

    @patch("revoice_app.agy.time.sleep")
    @patch("revoice_app.agy.signed_in", return_value=False)
    @patch("revoice_app.agy.executable", return_value="/test/agy")
    @patch("revoice_app.agy.terminal_command", return_value=["terminal", "agy", "login"])
    @patch("revoice_app.agy.subprocess.Popen")
    def test_terminal_success_requires_cli_session(self, popen, terminal, executable, status, sleep):
        popen.return_value.poll.return_value = 0
        with self.assertRaisesRegex(ValueError, "didn’t finish"):
            agy.login(manual=True)
        self.assertEqual(popen.call_args.args[0][-1], "--no-browser")
