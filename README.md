# Revoice

Revoice turns speech into editable text. The Linux app supports hands-free dictation and can paste into a verified target window on KDE Wayland. The portable Windows x64 preview supports shortcut recording, editing, local history, and manual copy and paste.

## Windows x64 preview

1. Download **revoice-windows-x64.zip** from [GitHub Releases](https://github.com/Lawliet2004/revoice/releases).
2. Extract the entire ZIP on Windows and double-click **Revoice.cmd**. The download includes Python and the audio libraries.
3. Choose **Sign in with Codex** or select your existing Codex profile.
4. Press **Ctrl+Alt+F9** to start and stop recording, or use the **Record** button. Click **Copy transcript** when the text is ready and paste it into your destination app.

Testing covered the launcher, shortcut, and synthetic audio under Wine. Physical Windows microphones and live provider sign-in still need verification. See the [Windows guide](windows/README.md) for microphone access, storage, and build instructions.

## Start dictating on Linux

1. Open **Revoice** and choose **Settings → Accounts → Use existing**. You can also open a dedicated login via **Sign in with Codex**, or choose a different Codex profile. Revoice reads the selected sign-in when you dictate and stores only its path.
2. Start anywhere. No text field is required. Automatic paste is on by default when a text box is focused, and can be toggled in **Settings → Dictation → Paste into the focused app**.
3. Hold **Ctrl+Super** while you speak, then release to transcribe. The result appears on Home and in the Library when history is enabled. **Super** is the Windows key.
4. For hands-free dictation, press the shortcut twice within half a second. You can also keep **Ctrl** held and tap **Super** twice. Tap the combination again and release the keys to finish.
5. Use **Settings → Dictation → Change shortcut** to choose **Shift+Super** or another combination. Turn off **Hold and double-press** for tap-to-start, tap-to-stop behavior.

The floating waveform appears during desktop dictation and disappears when dictation finishes or is cancelled. Click the waveform to stop recording or use **×** to cancel. **Start recording** in the dashboard records inside Revoice and makes a transcript you can copy.

Automatic paste requires a verified target window. When the target changes or Revoice can’t verify it, the transcript stays available for copying. Paste uses **Ctrl+V**, or **Ctrl+Shift+V** in recognized terminals. You can override that in Settings. Revoice checks for clipboard changes before publishing the transcript and before restoring the previous clipboard. For Qt image offers with many equivalent encodings, it restores the image as PNG. If an offer is too large to snapshot safely, the transcript stays available to copy. KDE identifies changes between windows. A detected focus change within the same window also cancels paste. Some apps do not report field changes.

## Correct and reuse transcripts

- **Dictionary** applies your own spelling rules to new transcripts before saving, copying or pasting. For example, replace “re voice” with “Revoice”. Rules match whole phrases regardless of capitalization. They stay in local settings until you remove them, even when you clear the library.
- **Clean up** removes common English fillers such as “um” and “uh” and tidies spacing in the editor. Use **Undo** on Linux or **Ctrl+Z** on Windows to restore the original. Changes in the editor leave saved transcripts untouched.
- On Linux, choose a microphone and spoken language above the recorder. Reopen text from **Recent** or search the **Library**. Use **Ctrl+Enter** in the editor to copy.

## Gemini Web (experimental)

1. Install Google Chrome and Playwright for the Python interpreter running Revoice. On Linux you can install Playwright separately with `uv venv --python /usr/bin/python3 ~/.local/share/revoice/web-runtime` and `uv pip install --python ~/.local/share/revoice/web-runtime/bin/python playwright==1.66.1`.
2. Select **Settings → Accounts → Voice typing → Gemini Web**.
3. Click **Open Gemini** and sign in to Google. Use the English Gemini interface.
4. Close that Chrome window and record normally. Leave AI polish off to avoid an additional provider request.

Revoice uses a dedicated Chrome profile under its data directory. Each audio segment is uploaded as a WAV to a new temporary chat. Google may retain temporary chats for safety. This integration relies on the website layout and requires temporary chats and file uploads. Site changes, login challenges or usage limits can interrupt transcription. Cancelling cannot retract an upload already sent. No extension or API key is required.

## Dictate with Google without an API key

1. Install the [Antigravity CLI](https://antigravity.google/docs/cli/) with ACP audio support.
2. Open **Settings → Accounts → Antigravity CLI → Connect Antigravity**. On Windows select **Agy → Connect Antigravity**.
3. Follow the prompts in the terminal and browser. Revoice checks `agy login --status` before showing a connected account.
4. Pick a dictation style and record. Leave **AI polish** off for keyless dictation.

Revoice uses the existing CLI account and its default model. The model must accept audio. Revoice sends WAV audio through the local ACP connection after recording or at a long segment boundary. Each segment starts a separate Antigravity session. Antigravity may retain conversations independently of the Revoice Library. Account limits apply. Revoice stores a connection flag and never copies CLI tokens. Switch providers to stop using the connection.

## Gemini dictation with an API key

1. Choose **Gemini · API key** in **Settings → Accounts** on Linux or the provider menu on Windows.
2. Save a [Gemini API key](https://aistudio.google.com/apikey). Revoice shares it with Gemini AI polish. Linux uses the desktop keyring when available. Windows and Linux without secret-tool keep the key for this session only.
3. Pick **Natural** to remove fillers and keep your final corrections, **Verbatim** to retain spoken wording, or **Professional** for more formal sentences and lists.

Gemini sends recorded audio to Google in segments of up to four minutes. API charges may apply. Short recordings appear after you stop. Use Auto-detect for mixed languages. Dictionary rules and optional AI polish still apply after transcription. Turn off AI polish to avoid a second editing request.

## Optional AI polish

1. Open **Settings → AI polish** on Linux or **AI polish** on Windows.
2. Enter a [Gemini API key](https://aistudio.google.com/apikey) or choose another provider. The default is Gemini 3.5 Flash-Lite with minimal reasoning.
3. On Linux, select **Test with sample** to try a grocery list using the current form.
4. Turn on **Polish after dictation**.
5. Select **Save changes**.

Polishing is off by default. Once enabled, Revoice sends the finished, dictionary-corrected text and editing prompt to the selected provider once per successful dictation. Free Gemini requests may be reviewed. Avoid sensitive text and check your provider’s billing and privacy settings. The polishing service receives no audio or history. If editing fails or the provider reports truncation, Revoice uses the original. With history enabled, **Original** in the Library opens the unedited version of a changed transcript.

Change the model ID, reasoning effort or editing prompt here. Leave the prompt blank to restore the built-in instructions. **Auto** omits the reasoning parameter. **None** requests no reasoning. Supported levels vary by model. For **Custom**, supply an HTTPS OpenAI-compatible base URL including the API version. Revoice appends `/chat/completions`.

Keys are scoped to the endpoint. Gemini transcription and Gemini polish share a key. Linux uses the desktop keyring through `libsecret-tools`. Windows keeps the key in memory for the session, so enter it again after restarting. Leave the key blank to reuse an existing key.

## Speech transcription

- **Codex** streams audio to the ChatGPT dictation service used by Codex. Settings shows **Connected via Codex** while that sign-in is selected. For a modifier-only shortcut, Revoice buffers audio locally until KDE confirms the first release. OpenAI can change this connection or its account eligibility. If disconnected, refresh the profile through Codex or select another connection in Settings.

All providers use the network. Hands-free dictation runs until you stop or cancel, subject to microphone and provider availability. Revoice splits long audio into provider-sized segments and combines the text for a single paste. If a later segment fails, completed text stays available to copy. Revoice keeps audio in memory during dictation and does not write the recording to disk. The Library keeps the text for three days, then removes it. Saving can be turned off, and the library can be cleared.

The words appear in Revoice while you speak. In a browser, Revoice leaves the transcript on the clipboard a little longer so the page can finish inserting it.

## Linux (Debian and Ubuntu)

The launcher uses the system Python with GTK bindings. On Debian 12 or Ubuntu 24.04 and newer, install the build dependencies first.

```sh
sudo apt install build-essential pkg-config libwayland-dev libwayland-bin
./build.sh --package
sudo apt install ./dist/revoice_0.4.1_$(dpkg --print-architecture).deb
```

Installing the package also installs the runtime dependencies, including `python3-gi-cairo`. For a source checkout, install the runtime packages listed in [build.sh](build.sh) before running `./revoice`. Install `libsecret-tools` to save AI polish keys in the desktop keyring. Use `revoice --background` for a tray launch, or `revoice --quit` to quit a running instance.

Revoice targets KDE Plasma on Wayland. Plasma 6.1 or newer supports modifier-only bindings. Hold and double-press on those bindings require KWin's version 5 key-state protocol, verified on Plasma 6.6. Older versions use tap-to-start, tap-to-stop for supported modifier-only bindings. Regular combinations use the desktop's global press and release events. Other desktops can use global shortcuts where their Global Shortcuts portal supports them. Automatic paste requires KDE window tracking, access to `/dev/uinput`, and, on Wayland, the compositor's ext-data-control protocol. The dashboard can record and copy results when a desktop integration is unavailable.

## Tests

```sh
/usr/bin/python3 -m unittest discover -s tests -v
./build.sh
./revoice --quit
PYTHONPATH=. /usr/bin/python3 tests/wayland_ui.py
PYTHONPATH=. /usr/bin/python3 tests/wayland_browser.py
```

The desktop tests use a fixed transcript and require KDE Wayland and `/dev/uinput`. The GTK test checks shortcuts, focus, concurrent clipboard copies, clipboard restoration, and overlay visibility. The browser test uses a temporary Chrome profile in each backend and verifies that paste replaces a selection even when the renderer handles it late. The GTK test saves screenshots in `build/qa/wayland/`.

## Contributing

See [the contribution guide](CONTRIBUTING.md) for test commands and bug reports. The [third-party notices](THIRD_PARTY_NOTICES.md) identify reused assets, protocols, and bundled components.

## References

The local UI uses styles and waveform markup adapted from Reflow. [Reflow design](https://github.com/Lawliet2004/reflow/blob/main/DESIGN.md) · [Reflow CSS](https://github.com/Lawliet2004/reflow/blob/main/src/styles/globals.css) · [Reflow gesture](https://github.com/Lawliet2004/reflow/blob/main/src-tauri/src/hotkey/gesture.rs).

The Wayland modifier helper uses KDE's key-state protocol. [KDE keystate](https://github.com/KDE/plasma-wayland-protocols/blob/master/src/protocols/keystate.xml).

The Codex streaming connection follows the protocol described by Speecher. [Speecher protocol notes](https://github.com/firemonster612/speecher/blob/master/docs/research/0004-codex-dictation-protocol.md).
