import base64
import io
import json
import queue
import threading
import unittest
from urllib.error import HTTPError
from collections import deque
from unittest.mock import patch

from revoice_app import speech


def audio_queue(*chunks):
    audio = queue.Queue()
    for chunk in (*chunks, None):
        audio.put(chunk)
    return audio


class DictationSocket:
    def __init__(self, transcript):
        self.transcript = transcript
        self.events = deque()
        self.chunks = []
        self.flushed = False

    def __enter__(self):
        return self

    def __exit__(self, *_failure):
        pass

    def send(self, message):
        event = json.loads(message)
        kind = event["type"]
        if kind == "session.start":
            self.events.append({"type": "session.started"})
        elif kind == "audio.append":
            self.chunks.append(base64.b64decode(event["audio"]))
        elif kind == "audio.flush":
            self.flushed = True
        elif kind == "session.close":
            self.events.append({"type": "transcript.final", "utterance_id": "1", "text": self.transcript})
            self.events.append({"type": "session.updated", "status": "closed"})

    def recv(self, timeout):
        if not self.events:
            raise TimeoutError
        return json.dumps(self.events.popleft())


class ClaudeSocket:
    def __init__(self, closing):
        self.closing = [json.dumps(event) for event in closing]
        self.events = deque()
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *_failure):
        return False

    def send(self, message):
        self.sent.append(message)
        if isinstance(message, str) and json.loads(message).get("type") == "CloseStream":
            self.events.extend(self.closing)

    def recv(self, timeout):
        if not self.events:
            raise TimeoutError
        return self.events.popleft()


class ContinuousDictationTests(unittest.TestCase):
    def setUp(self):
        self.chunks = [bytes((value, 0)) * (speech.CHUNK // 2) for value in range(1, 6)]
        self.cancelled = threading.Event()

    def test_codex_rollover_keeps_all_audio_and_final_text_in_order(self):
        sockets = [DictationSocket("First part."), DictationSocket("Second part."), DictationSocket("Last part.")]
        with patch.object(speech, "SEGMENT_BYTES", 2 * speech.CHUNK), patch.object(
            speech, "connect", side_effect=sockets,
        ):
            text = speech.codex_dictate(audio_queue(*self.chunks), "test", "", self.cancelled, lambda _: None)
        self.assertEqual(text, "First part. Second part. Last part.")
        self.assertEqual([socket.chunks for socket in sockets],
                         [self.chunks[:2], self.chunks[2:4], self.chunks[4:]])
        self.assertTrue(all(socket.flushed for socket in sockets))

    def test_codex_release_on_a_boundary_finishes_without_an_empty_session(self):
        with patch.object(speech, "SEGMENT_BYTES", 2 * speech.CHUNK), patch.object(
            speech, "connect", return_value=DictationSocket("Finished."),
        ) as connect:
            self.assertEqual(
                speech.codex_dictate(audio_queue(*self.chunks[:2]), "test", "", self.cancelled, lambda _: None),
                "Finished.",
            )
            connect.assert_called_once()

    def test_api_batches_long_audio_and_includes_the_final_short_segment(self):
        submitted = []

        def transcribe(pcm, _key, _language):
            submitted.append(bytes(pcm))
            return f"Part {len(submitted)}."

        with patch.object(speech, "SEGMENT_BYTES", 2 * speech.CHUNK), patch.object(
            speech, "api_dictate", side_effect=transcribe,
        ):
            text = speech.api_segments(audio_queue(*self.chunks), "test", "en", self.cancelled)
        self.assertEqual(text, "Part 1. Part 2. Part 3.")
        self.assertEqual(submitted, [b"".join(self.chunks[:2]), b"".join(self.chunks[2:4]), self.chunks[4]])

    def test_cancelled_recordings_do_not_open_a_connection(self):
        self.cancelled.set()
        with patch.object(speech, "connect") as connect, patch.object(speech, "api_dictate") as transcribe:
            with self.assertRaises(speech.Cancelled):
                speech.codex_dictate(audio_queue(*self.chunks), "test", "", self.cancelled, lambda _: None)
            with self.assertRaises(speech.Cancelled):
                speech.api_segments(audio_queue(*self.chunks), "test", "", self.cancelled)
            with self.assertRaises(speech.Cancelled):
                speech.claude_dictate(audio_queue(*self.chunks), "test", "", self.cancelled, lambda _: None)
            connect.assert_not_called()
            transcribe.assert_not_called()

    def test_claude_streams_audio_and_joins_finished_utterances(self):
        socket = ClaudeSocket([
            {"type": "TranscriptText", "data": "Hello"},
            {"type": "TranscriptEndpoint"},
            {"type": "TranscriptText", "data": "world"},
            {"type": "TranscriptEndpoint"},
        ])
        seen = []
        with patch.object(speech, "CLAUDE_QUIET", 0), patch.object(speech, "connect", return_value=socket) as connect:
            text = speech.claude_dictate(audio_queue(b"\x00\x10" * 80), "token", "en", self.cancelled, seen.append)
        self.assertEqual(text, "Hello world")
        self.assertIn("Hello", seen)
        self.assertTrue(any(isinstance(item, bytes) and item for item in socket.sent))
        self.assertIn('{"type":"KeepAlive"}', socket.sent)
        self.assertIn('{"type":"CloseStream"}', socket.sent)
        url = connect.call_args.args[0]
        self.assertIn("/api/ws/speech_to_text/voice_stream", url)
        self.assertIn("language=en", url)
        self.assertEqual(connect.call_args.kwargs["user_agent_header"], speech.CLAUDE_AGENT)
        self.assertIn(("x-app", "cli"), connect.call_args.kwargs["additional_headers"])
        self.assertTrue(dict(connect.call_args.kwargs["additional_headers"])["Authorization"].startswith("Bearer "))

    def test_claude_error_keeps_text_that_already_arrived(self):
        recording, events = self.recording("claude")
        socket = ClaudeSocket([
            {"type": "TranscriptText", "data": "Completed text."},
            {"type": "TranscriptEndpoint"},
            {"type": "TranscriptError", "error_code": "timeout"},
        ])
        with patch.object(speech, "CLAUDE_QUIET", 0), patch.object(speech, "connect", return_value=socket):
            recording.transcribe()
        error = next(event for event in events if event[0] == "error")
        self.assertIn("Claude couldn’t finish", error[1])
        self.assertEqual(error[2:], ("Completed text.", .2))
        self.assertIn(("partial", "Completed text."), events)

    def test_level_ignores_a_trailing_odd_byte(self):
        self.assertGreaterEqual(speech.level(b"\x00\x10\xff"), 0)

    def test_api_later_failure_reports_completed_text(self):
        recording, events = self.recording("openai")
        unavailable = HTTPError("https://example.invalid", 503, "Unavailable", {}, None)
        with patch.object(speech, "SEGMENT_BYTES", speech.CHUNK), patch.object(
            speech, "api_dictate", side_effect=["Completed text.", unavailable],
        ):
            recording.transcribe()
        self.assertEqual(events, [("error", "The transcription service returned HTTP 503.", "Completed text.", .2)])

    def test_api_malformed_response_reports_an_error(self):
        for body in (b'{"text": null}', b'[]', b'{"text": 123}', b'invalid', b'{}', b'{"text": "\\ud800"}'):
            recording, events = self.recording("openai")
            with self.subTest(body=body), patch.object(speech.urllib.request, "urlopen", return_value=io.BytesIO(body)):
                recording.transcribe()
                self.assertEqual(events, [("error", "OpenAI returned an invalid transcription response.")])

    def test_codex_session_error_preserves_finalized_utterances(self):
        recording, events = self.recording("codex")
        socket = DictationSocket("Completed text.")
        send = socket.send

        def fail_after_final(message):
            send(message)
            if json.loads(message)["type"] == "session.close":
                socket.events.pop()
                socket.events.append({"type": "transcript.failed", "error": None})

        with patch.object(speech, "connect", return_value=socket), patch.object(socket, "send", fail_after_final):
            recording.transcribe()
        self.assertEqual(events[0][0], "error")
        self.assertEqual(events[0][2:], ("Completed text.", .2))

    def test_codex_later_connection_failure_preserves_completed_session(self):
        recording, events = self.recording("codex")
        calls = 0

        def connect_side_effect(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return DictationSocket("Completed session.")
            raise OSError()

        with patch.object(speech, "SEGMENT_BYTES", speech.CHUNK), patch.object(
            speech, "RETRY_BACKOFF", (0,),
        ), patch.object(speech, "connect", side_effect=connect_side_effect):
            recording.transcribe()
        self.assertEqual(events[0][0], "error")
        self.assertEqual(events[0][2:], ("Completed session.", .2))
        self.assertEqual(calls, 1 + speech.MAX_SESSION_RETRIES + 1)

    def test_codex_recovers_from_close_timeout_and_replays_unfinalized_audio(self):
        class HangingCloseSocket(DictationSocket):
            def send(self, message):
                event = json.loads(message)
                if event["type"] == "session.close":
                    return
                super().send(message)

        first_socket = HangingCloseSocket("Lost on timeout")
        second_socket = DictationSocket("Recovered segment.")
        third_socket = DictationSocket("Next segment.")
        with patch.object(speech, "SEGMENT_BYTES", 2 * speech.CHUNK), patch.object(
            speech, "CLOSE_TIMEOUT_SECONDS", 0.01,
        ), patch.object(speech, "RETRY_BACKOFF", (0,)), patch.object(
            speech, "connect", side_effect=[first_socket, second_socket, third_socket],
        ):
            text = speech.codex_dictate(audio_queue(*self.chunks[:3]), "test", "", self.cancelled, lambda _: None)
        self.assertEqual(text, "Recovered segment. Next segment.")
        self.assertEqual(first_socket.chunks, self.chunks[:2])
        self.assertEqual(second_socket.chunks, self.chunks[:2])
        self.assertEqual(third_socket.chunks, self.chunks[2:3])

    def test_codex_recovers_mid_session_keeping_finalized_and_replaying_only_unfinalized(self):
        class DropAfterFirstUtterance(DictationSocket):
            def send(self, message):
                event = json.loads(message)
                if event["type"] == "audio.append":
                    super().send(message)
                    if len(self.chunks) == 1:
                        self.events.append({"type": "transcript.final", "utterance_id": "u1", "text": "First sentence."})
                    elif len(self.chunks) == 2:
                        raise OSError("connection dropped")
                else:
                    super().send(message)

        first_socket = DropAfterFirstUtterance("")
        second_socket = DictationSocket("Second sentence.")
        with patch.object(speech, "RETRY_BACKOFF", (0,)), patch.object(
            speech, "connect", side_effect=[first_socket, second_socket],
        ):
            text = speech.codex_dictate(audio_queue(*self.chunks[:3]), "test", "", self.cancelled, lambda _: None)
        self.assertEqual(text, "First sentence. Second sentence.")
        self.assertEqual(second_socket.chunks, self.chunks[1:3])

    def test_codex_close_timeout_after_all_text_finalized_finishes_cleanly(self):
        class TimeoutAfterFinalSocket(DictationSocket):
            def send(self, message):
                event = json.loads(message)
                if event["type"] == "session.close":
                    self.events.append({"type": "transcript.final", "utterance_id": "1", "text": self.transcript})
                    return
                super().send(message)

        with patch.object(speech, "CLOSE_TIMEOUT_SECONDS", 0.01), patch.object(
            speech, "RETRY_BACKOFF", (0,),
        ), patch.object(speech, "connect", return_value=TimeoutAfterFinalSocket("All done.")) as connect:
            text = speech.codex_dictate(audio_queue(*self.chunks[:2]), "test", "", self.cancelled, lambda _: None)
        self.assertEqual(text, "All done.")
        connect.assert_called_once()

    def test_codex_stops_immediately_on_auth_error(self):
        class AuthFailSocket(DictationSocket):
            def send(self, message):
                event = json.loads(message)
                if event["type"] == "session.start":
                    self.events.append({"type": "session.error", "error": {"code": "unauthorized"}})

        with patch.object(speech, "RETRY_BACKOFF", (0,)), patch.object(
            speech, "connect", return_value=AuthFailSocket(""),
        ) as connect:
            with self.assertRaises(speech.SpeechError) as caught:
                speech.codex_dictate(audio_queue(*self.chunks[:2]), "test", "", self.cancelled, lambda _: None)
        self.assertIn("expired or was declined", str(caught.exception))
        connect.assert_called_once()

    def test_codex_refreshes_token_between_rotations(self):
        sockets = [DictationSocket("Part 1."), DictationSocket("Part 2.")]
        tokens = iter(["refreshed-token"])
        with patch.object(speech, "SEGMENT_BYTES", 2 * speech.CHUNK), patch.object(
            speech, "connect", side_effect=sockets,
        ) as connect:
            text = speech.codex_dictate(
                audio_queue(*self.chunks[:3]), "initial-token", "", self.cancelled, lambda _: None,
                refresh_token=lambda: next(tokens),
            )
        self.assertEqual(text, "Part 1. Part 2.")
        self.assertIn("openai-bearer.initial-token", connect.call_args_list[0].kwargs["subprotocols"])
        self.assertIn("openai-bearer.refreshed-token", connect.call_args_list[1].kwargs["subprotocols"])

    def test_claude_recovers_from_transient_drop_and_replays_unfinalized_audio(self):
        class DroppingClaudeSocket(ClaudeSocket):
            def __init__(self):
                super().__init__([])
                self.pcm_count = 0

            def send(self, message):
                super().send(message)
                if isinstance(message, bytes):
                    self.pcm_count += 1
                    if self.pcm_count == 1:
                        self.events.append(json.dumps({"type": "TranscriptText", "data": "Part one"}))
                        self.events.append(json.dumps({"type": "TranscriptEndpoint"}))
                    elif self.pcm_count == 2:
                        raise OSError("dropped")

        first = DroppingClaudeSocket()
        second = ClaudeSocket([
            {"type": "TranscriptText", "data": "part two"},
            {"type": "TranscriptEndpoint"},
        ])
        with patch.object(speech, "CLAUDE_QUIET", 0), patch.object(
            speech, "RETRY_BACKOFF", (0,),
        ), patch.object(speech, "connect", side_effect=[first, second]):
            text = speech.claude_dictate(audio_queue(*self.chunks[:3]), "token", "en", self.cancelled, lambda _: None)
        self.assertEqual(text, "Part one part two")
        replayed_pcm = [item for item in second.sent if isinstance(item, bytes)]
        self.assertEqual(replayed_pcm, self.chunks[1:3])

    def test_audio_capture_candidates_falls_back_from_pipewire_to_pulse_and_alsa(self):
        with patch.object(speech.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}" if name in ("parec", "arecord") else None):
            candidates = speech.audio_capture_candidates()
        self.assertEqual([name for name, _ in candidates], ["parec", "arecord"])

        with patch.object(speech.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch.object(speech, "_pipewire_running", return_value=True):
            candidates_pw = speech.audio_capture_candidates("mic-1")
        self.assertEqual([name for name, _ in candidates_pw], ["pw-record", "parec", "arecord"])
        self.assertIn("--target=mic-1", candidates_pw[0][1])
        self.assertIn("--device=mic-1", candidates_pw[1][1])

        with patch.object(speech.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"):
            candidates_alsa = speech.audio_capture_candidates("alsa:plughw:0,0")
        self.assertEqual([name for name, _ in candidates_alsa], ["arecord"])
        self.assertIn("plughw:0,0", candidates_alsa[0][1])

    def test_recording_switches_to_fallback_backend_if_first_exits_empty(self):
        class FakeProc:
            def __init__(self, data):
                self.stdout = io.BytesIO(data)
                self._done = False

            def poll(self):
                return 0 if self._done else None

            def terminate(self):
                self._done = True

            def wait(self, timeout=None):
                self._done = True
                return 0

        events = []
        rec = speech.Recording({"provider": "codex", "language": "", "device": ""}, "test", lambda *e: events.append(e))
        first = FakeProc(b"")
        second = FakeProc(self.chunks[0])
        rec._candidates = [("parec", ["parec"])]
        rec.process = first

        def fake_spawn(args):
            rec.process = second
            rec.stopping.set()
            return second

        with patch.object(rec, "_spawn", side_effect=fake_spawn):
            rec.capture()
        # First backend failed cleanly with 0 bytes -> switched to second without error
        self.assertIsNone(rec.capture_error)
        self.assertFalse(any(e[0] == "error" for e in events))

    def test_codex_fast_finishes_when_already_finalized_and_trailing_audio_is_silent(self):
        class AlreadyFinalizedSocket:
            def __init__(self):
                self.events = deque()
                self.sent = []
                self.received_after_close = False

            def __enter__(self):
                return self

            def __exit__(self, *_failure):
                pass

            def send(self, message):
                kind = json.loads(message)["type"]
                self.sent.append(kind)
                if kind == "session.start":
                    self.events.append({"type": "session.started"})
                elif kind == "audio.append" and self.sent.count("audio.append") == 1:
                    self.events.append({"type": "transcript.final", "utterance_id": "1", "text": "Quick line."})

            def recv(self, timeout):
                if "session.close" in self.sent:
                    self.received_after_close = True
                if not self.events:
                    raise TimeoutError
                return json.dumps(self.events.popleft())

        socket = AlreadyFinalizedSocket()
        speech_chunk = b"\x00\x04" * (speech.CHUNK // 2)
        silent_chunk = b"\x00\x00" * (speech.CHUNK // 2)
        with patch.object(speech, "connect", return_value=socket):
            text = speech.codex_dictate(
                audio_queue(speech_chunk, silent_chunk), "test", "", self.cancelled, lambda _: None,
            )
        self.assertEqual(text, "Quick line.")
        self.assertIn("session.close", socket.sent)
        self.assertNotIn("audio.flush", socket.sent)
        self.assertFalse(socket.received_after_close)

    def recording(self, provider):
        events = []
        recording = speech.Recording({"provider": provider, "language": ""}, "test", lambda *event: events.append(event))
        recording.audio = audio_queue(*self.chunks[:2])
        recording.byte_count = len(self.chunks[:2]) * speech.CHUNK
        return recording, events


if __name__ == "__main__":
    unittest.main()
