"""Antigravity CLI sign-in and one isolated ACP audio prompt per segment."""

from datetime import datetime
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def executable():
    name = "agy.exe" if os.name == "nt" else "agy"
    local = Path.home() / ".local" / "bin" / name
    path = shutil.which(name) or (str(local) if local.is_file() else None)
    if not path:
        raise ValueError("Install Antigravity CLI (agy) to use this connection.")
    return path


def signed_in():
    try:
        return subprocess.run([executable(), "login", "--status"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=10, creationflags=_FLAGS).returncode == 0
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Couldn’t check Antigravity. Try agy login --status in a terminal.") from None


def quota_note():
    """Use the CLI's human-readable table only for display, never to block requests."""
    try:
        result = subprocess.run([executable(), "usage"], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=30, creationflags=_FLAGS)
        for line in (result.stdout + "\n" + result.stderr).splitlines():
            fields = line.split("\t")
            if len(fields) < 4 or fields[0] != "Gemini Models" or fields[2] != "0%":
                continue
            reset = datetime.fromisoformat(fields[3].replace("Z", "+00:00")).astimezone()
            period = fields[1].removesuffix(" Remaining").lower()
            return f"Gemini {period} reached. Resets {reset:%b %d at %H:%M %Z}. Choose Codex to dictate now."
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return ""


def terminal_command(cli):
    if os.name == "nt":
        return [cli, "login"]
    for name, args in (("konsole", ["--separate", "-e"]), ("gnome-terminal", ["--wait", "--"]),
                       ("xfce4-terminal", ["--disable-server", "-x"]), ("kitty", ["--"]),
                       ("x-terminal-emulator", ["-e"]), ("xterm", ["-e"])):
        terminal = shutil.which(name)
        if terminal:
            return [terminal, *args, cli, "login"]
    raise ValueError("Run agy login in a terminal, then reconnect.")


def login(manual=False):
    if not signed_in():
        command = terminal_command(executable())
        if manual:
            command.append("--no-browser")
        try:
            process = subprocess.Popen(command, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        except OSError:
            raise ValueError("Couldn’t open a terminal. Run agy login, then reconnect.") from None
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            time.sleep(1)
            if signed_in():
                break
            if process.poll() is not None:
                raise ValueError("Sign-in didn’t finish. Run agy login in a terminal and complete every prompt.")
        else:
            raise ValueError("Sign-in timed out. Finish in the terminal, then reconnect.")
    return {"provider": "agy", "agy_connected": True}


def transcribe(prompt, audio, cancelled):
    from .speech import SpeechError

    with tempfile.TemporaryDirectory(prefix="revoice-") as cwd:
        with subprocess.Popen([executable(), "acp", "--stdio", "--sandbox",
                               "--include-default-customizations=false", "--disable-telemetry"],
                              cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=_FLAGS) as proc:
            messages = queue.Queue()

            def read():
                try:
                    for line in proc.stdout:
                        messages.put(json.loads(line))
                except (ValueError, OSError):
                    pass
                finally:
                    messages.put(None)

            threading.Thread(target=read, daemon=True).start()
            try:
                return exchange(proc.stdin, messages, cwd, prompt, audio, cancelled)
            except (BrokenPipeError, AttributeError, KeyError, TypeError):
                raise SpeechError("Unexpected Antigravity response. Check agy login and update the CLI.") from None
            finally:
                if proc.poll() is None:
                    proc.kill()


def exchange(stream, messages, cwd, prompt, audio, cancelled):
    from .speech import Cancelled, SpeechError

    deadline = time.monotonic() + 120
    chunks = []
    session = None

    def request(number, method, params):
        packet = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        stream.write(json.dumps(packet).encode() + b"\n")
        stream.flush()
        while True:
            if cancelled.is_set():
                raise Cancelled
            if time.monotonic() >= deadline:
                raise SpeechError("Antigravity timed out. Try a shorter recording.")
            try:
                msg = messages.get(timeout=.15)
            except queue.Empty:
                continue
            if msg is None:
                raise SpeechError("Antigravity disconnected. Check agy login.")
            if msg.get("method") == "session/update":
                params = msg["params"]
                if not session or params.get("sessionId") != session:
                    continue
                update = params["update"]
                kind = update.get("sessionUpdate")
                if kind in ("tool_call", "tool_call_update"):
                    raise SpeechError("Antigravity attempted a tool call instead of transcribing.")
                if kind == "agent_message_chunk" and update["content"]["type"] == "text":
                    chunks.append(update["content"]["text"])
            elif "method" in msg and "id" in msg:
                raise SpeechError("Antigravity requested additional permissions. Dictation stopped.")
            elif msg.get("id") == number:
                if "error" in msg:
                    if msg["error"].get("code") == -32000:
                        raise SpeechError("Sign in with Antigravity under Accounts or run agy login.")
                    raise SpeechError("Antigravity rejected the request. Check account quota and model audio support.")
                return msg["result"]

    init = request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
    if not init["agentCapabilities"].get("promptCapabilities", {}).get("audio"):
        raise SpeechError("Update Antigravity CLI to a version with ACP audio support.")
    session = request(2, "session/new", {"cwd": cwd, "mcpServers": []})["sessionId"]
    result = request(3, "session/prompt", {"sessionId": session, "prompt": [
        {"type": "text", "text": prompt + " Do not use tools."},
        {"type": "audio", "mimeType": "audio/wav", "data": audio},
    ]})
    if result.get("stopReason") != "end_turn":
        raise SpeechError("Antigravity returned an incomplete transcript.")
    text = "".join(chunks).strip()
    if text.startswith("⚠") or text.lower().startswith("your ai credits balance is too low"):
        if any(word in text.lower() for word in ("credits", "quota", "limit")):
            raise SpeechError("Antigravity usage limit reached. Check Accounts or switch to Codex.")
        raise SpeechError("Antigravity returned a warning instead of a transcript. Check the CLI.")
    return text
