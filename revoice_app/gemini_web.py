"""Optional Gemini Web transcription using a dedicated local Chrome profile."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .config import DATA, valid_text

PROFILE = DATA / "gemini-browser"
URL = "https://gemini.google.com/app"
_LOCK = threading.Lock()


def chrome():
    for name in ("google-chrome", "google-chrome-stable", "chromium"):
        path = shutil.which(name)
        if path:
            return path
    if os.name == "nt":
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if os.getenv(key):
                path = Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe"
                if path.is_file():
                    return str(path)
    raise ValueError("Install Chrome to use Gemini Web.")


def runtime():
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    packages = DATA / "web-runtime" / ("Lib" if os.name == "nt" else f"lib/{version}") / "site-packages"
    if packages.is_dir() and str(packages) not in sys.path:
        sys.path.append(str(packages))
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise ValueError("Install the optional Gemini Web runtime. See the Revoice README.") from None
    return async_playwright


def open_login():
    runtime()
    PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
    return subprocess.Popen([chrome(), f"--user-data-dir={PROFILE}", "--no-first-run",
                      "--no-default-browser-check", "--disable-background-mode", URL],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ready():
    if not (PROFILE / "Default").is_dir():
        raise ValueError("Open Gemini Web in Accounts, sign in and close the setup window.")
    runtime()
    return chrome()


def extract(text, marker):
    match = re.fullmatch(re.escape(marker) + r"\s*(.*?)\s*" + re.escape(marker), text.strip(), re.S)
    if not match or not valid_text(match[1]) or marker in match[1]:
        raise ValueError("Gemini Web didn’t return a complete transcript. Check usage limits or try again.")
    return "" if match[1] == "<silence>" else match[1]


async def submit(page, audio, prompt):
    await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
    button = lambda name: page.get_by_role("button", name=name, exact=True)
    temporary = button("Turn off temporary chat")
    if not await temporary.is_visible():
        try:
            await button("Turn on temporary chat").click(timeout=15000)
        except Exception:
            raise ValueError("Open Gemini Web in Accounts and check sign-in and English temporary chat access.") from None
    await temporary.wait_for(timeout=10000)
    if urlsplit(page.url).netloc != "gemini.google.com" or await page.locator("model-response").count():
        raise ValueError("Couldn’t start a fresh temporary Gemini chat.")
    await button("Upload and tools").click()
    async with page.expect_file_chooser() as event:
        await page.get_by_role("menuitem", name=re.compile("^Upload files")).click()
    await (await event.value).set_files({"name": "dictation.wav", "mimeType": "audio/wav", "buffer": audio})
    await button("close dictation").wait_for()
    marker = "RV" + uuid.uuid4().hex[:10]
    await page.get_by_role("textbox", name="Enter a prompt for Gemini").fill(
        prompt + f" Wrap the transcript between two identical plain text markers {marker} "
        f"(first and last line). No citations or Markdown. For silence wrap <silence> the same way.")
    if not await temporary.is_visible() or urlsplit(page.url).netloc != "gemini.google.com":
        raise ValueError("Temporary chat ended before sending.")
    await button("Send message").click()
    response = page.locator("model-response")
    await response.get_by_role("button", name="Copy", exact=True).wait_for(timeout=100000)
    body = response.locator("message-content .markdown")
    text = await body.evaluate("""node => {
        const copy = node.cloneNode(true);
        copy.querySelectorAll('button, sup, [role="button"]').forEach(item => item.remove());
        copy.querySelectorAll('p, br, li, h1, h2, h3').forEach(item => item.after('\\n'));
        return copy.textContent;
    }""")
    return extract(text, marker)


async def run(audio, prompt, cancelled):
    from .speech import Cancelled
    async with runtime()() as driver:
        context = await driver.chromium.launch_persistent_context(
            str(PROFILE), executable_path=ready(), headless=True, chromium_sandbox=True,
            ignore_default_args=["--password-store=basic", "--use-mock-keychain"],
            args=["--lang=en-US"], locale="en-US", timeout=20000)
        try:
            page = await context.new_page()
            page.set_default_timeout(15000)
            task = asyncio.create_task(submit(page, audio, prompt))
            try:
                while not task.done():
                    if cancelled.is_set():
                        raise Cancelled
                    await asyncio.wait([task], timeout=.15)
                return task.result()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        finally:
            await context.close()


def dictate(pcm, language, mode, cancelled):
    from .speech import Cancelled, SpeechError, RATE, SILENCE_PEAK_THRESHOLD, level, wav_data, dictation_prompt
    if cancelled.is_set():
        raise Cancelled
    if len(pcm) < RATE // 3 or level(pcm) < SILENCE_PEAK_THRESHOLD:
        return ""
    if not _LOCK.acquire(blocking=False):
        raise SpeechError("Wait for the previous Gemini Web session to close.")
    try:
        return asyncio.run(asyncio.wait_for(run(wav_data(pcm), dictation_prompt(language, mode), cancelled), 160))
    except Cancelled:
        raise
    except ValueError as error:
        raise SpeechError(str(error)) from None
    except Exception:
        raise SpeechError("Gemini Web failed. Close the setup window, check your connection and retry.") from None
    finally:
        _LOCK.release()
