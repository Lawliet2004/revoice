"""Windows dashboard. Speech providers and transcript storage are shared with Linux."""

import os
import queue
import shutil
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import agy, google_auth, polish
from .config import MODES, Store, codex_token, connection_label
from .speech import SpeechError, clean_transcript
from .windows_audio import WindowsRecording
from .windows_desktop import WindowsDesktop, single_instance

class Dashboard:
    def __init__(self, root, store, desktop_factory=WindowsDesktop, recording_factory=WindowsRecording):
        self.root = root
        self.store = store
        self.recording_factory = recording_factory
        self.events = queue.SimpleQueue()
        self.recording = None
        self.state = "idle"
        self.generation = 0
        self.in_dialog = False
        self.profile = tk.StringVar(value=store.settings["codex_auth"])
        self.keep_history = tk.BooleanVar(value=store.settings["save_history"])
        self.status = tk.StringVar()
        self.shortcut = tk.StringVar(value="Registering the global shortcut…")
        self.build()
        self.desktop = desktop_factory(lambda *event: self.events.put(event))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.poll_timer = self.root.after(35, self.poll)

    def build(self):
        self.root.title("Revoice")
        self.root.geometry("780x610")
        self.root.minsize(650, 550)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        ink, muted = "#202238", "#535773"
        style.configure(".", background="white", foreground=ink, font=("Segoe UI", 10))
        style.configure("TLabel", background="white")
        style.configure("Title.TLabel", font=("Segoe UI", 19, "bold"))
        style.configure("Heading.TLabel", font=("Segoe UI", 12, "bold"))
        style.configure("Subtle.TLabel", foreground=muted, font=("Segoe UI", 9))
        style.configure("TCombobox", padding=6, bordercolor="#dcdeeb", arrowcolor=muted)
        style.map("TCombobox", fieldbackground=[("readonly", "white")])
        style.configure("TEntry", padding=6, bordercolor="#dcdeeb")
        style.configure("Vertical.TScrollbar", background="#e3e4ee", troughcolor="#f5f6fb", borderwidth=0)
        style.configure("TButton", borderwidth=0, padding=(12, 8), background="#f1f2f8")
        style.map("TButton", background=[("active", "#e6e6f5")])
        style.configure("Primary.TButton", foreground="white", background=ink)
        style.map("Primary.TButton", background=[("active", "#383b56")])
        style.configure("Recorder.TFrame", background="#f0effc")
        style.configure("Recorder.TLabel", background="#f0effc", foreground=muted)
        for mode, color in (("Record", "#6052d8"), ("Stop", "#c53249")):
            style.configure(mode + ".TButton", background=color, foreground="white",
                            font=("Segoe UI", 11, "bold"), padding=(20, 11))
            style.map(mode + ".TButton", background=[("active", ink)])
        main = ttk.Frame(self.root, padding=(26, 20))
        main.pack(fill="both", expand=True)
        heading = ttk.Frame(main)
        heading.pack(fill="x")
        ttk.Label(heading, text="Revoice", style="Title.TLabel").pack(side="left")
        ttk.Button(heading, text="Dictionary", command=self.dictionary).pack(side="right")
        ttk.Button(heading, text="AI polish", command=self.polish_settings).pack(side="right", padx=6)
        self.connection_label = ttk.Label(heading, style="Subtle.TLabel")
        self.connection_label.pack(side="right", padx=15)

        connection = ttk.Frame(main)
        connection.pack(fill="x", pady=16)
        self.provider = ttk.Combobox(connection, values=["Codex", "Agy", "Google", "Gemini"], state="readonly", width=10)
        self.provider.set(self.store.settings["provider"].title())
        self.provider.pack(side="left", padx=(0, 8))
        self.provider.bind("<<ComboboxSelected>>", self.change_provider)
        self.codex_controls = ttk.Frame(connection)
        ttk.Button(self.codex_controls, text="Sign in with Codex", command=self.sign_codex).pack(side="left", padx=(0, 8))
        ttk.Button(self.codex_controls, text="Choose profile…", command=self.choose_profile).pack(side="left")
        self.gemini_controls = ttk.Frame(connection)
        self.auth_button = ttk.Button(self.gemini_controls)
        self.auth_button.pack(side="left")
        mode = ttk.Combobox(self.gemini_controls, values=list(MODES.values()), state="readonly", width=14)
        mode.set(MODES[self.store.settings["gemini_mode"]])
        mode.pack(side="left", padx=8)
        mode.bind("<<ComboboxSelected>>", lambda _: self.save_setting("gemini_mode", mode.get().lower()))
        self.update_connection()

        controls = ttk.Frame(main, padding=18, style="Recorder.TFrame")
        controls.pack(fill="x")
        actions = ttk.Frame(controls, style="Recorder.TFrame")
        actions.pack()
        self.record_button = ttk.Button(actions, text="Start recording", command=self.toggle, style="Record.TButton")
        self.record_button.pack(side="left")
        self.cancel_button = ttk.Button(actions, text="Cancel", command=self.cancel)
        ttk.Label(controls, textvariable=self.shortcut, style="Recorder.TLabel").pack(pady=(10, 0))
        ttk.Label(main, textvariable=self.status, style="Subtle.TLabel", wraplength=570).pack(anchor="w", pady=(8, 12))

        toolbar = ttk.Frame(main)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Label(toolbar, text="Transcript", style="Heading.TLabel").pack(side="left")
        self.history = ttk.Combobox(toolbar, state="readonly", width=26)
        self.history.pack(side="right")
        self.history.bind("<<ComboboxSelected>>", self.load_history)
        editor = ttk.Frame(main)
        self.transcript = tk.Text(editor, wrap="word", undo=True, font=("Segoe UI", 12), padx=14, pady=12,
                                  height=1, width=30, relief="flat", foreground=ink, highlightthickness=1,
                                  highlightbackground="#dcdeeb", highlightcolor="#6052d8")
        scrollbar = ttk.Scrollbar(editor, command=self.transcript.yview)
        scrollbar.pack(side="right", fill="y")
        self.transcript.configure(yscrollcommand=scrollbar.set)
        self.transcript.pack(fill="both", expand=True)
        self.transcript.bind("<Control-Return>", lambda _: self.copy() or "break")
        self.root.bind("<Escape>", lambda _: self.cancel() if self.state != "idle" else None)
        footer = ttk.Frame(main)
        footer.pack(fill="x", side="bottom", pady=(10, 12))
        self.clean_button = ttk.Button(footer, text="Clean up", command=self.clean)
        self.clean_button.pack(side="left")
        ttk.Button(footer, text="Copy transcript", style="Primary.TButton", command=self.copy).pack(side="right")
        options = ttk.Frame(main)
        options.pack(side="bottom", fill="x", before=footer)
        editor.pack(fill="both", expand=True)
        ttk.Checkbutton(options, text="Keep transcripts for 3 days", variable=self.keep_history,
                        command=lambda: self.save_setting("save_history", self.keep_history.get())).pack(side="left")
        self.clear_button = ttk.Button(options, text="Clear library…", command=self.clear_history)
        self.clear_button.pack(side="right")
        self.refresh_history()
        if self.store.history:
            self.display(self.store.history[0]["text"])

    def change_provider(self, _event):
        if not self.save_setting("provider", self.provider.get().lower()):
            self.provider.set(self.store.settings["provider"].title())
        self.update_connection()

    def google_login(self):
        self.in_dialog = True
        project = "" if self.store.settings["provider"] == "agy" else simpledialog.askstring("Sign in with Google",
            "Enter a Cloud project ID with the Gemini API enabled.\nGoogle receives your audio. API charges may apply.",
            initialvalue=self.store.settings["google_project"], parent=self.root)
        if project is None:
            self.in_dialog = False
            return
        self.provider.configure(state="disabled")
        self.auth_button.configure(state="disabled")
        self.status.set("Finish Google sign-in in your browser.")

        use_agy = self.store.settings["provider"] == "agy"

        def authorize():
            try:
                values = agy.login() if use_agy else google_auth.login(project.strip())
                self.events.put(("google", values, ""))
            except ValueError as error:
                self.events.put(("google", None, str(error)))

        threading.Thread(target=authorize, daemon=True).start()

    def set_gemini_key(self):
        self.in_dialog = True
        try:
            key = simpledialog.askstring("Gemini API key",
                "Google receives your audio. API charges may apply.\n"
                "Shared with Gemini AI polish for this session. Leave blank to remove.",
                show="*", parent=self.root)
            if key is not None:
                polish.gemini_key(key.strip())
                self.update_connection()
        finally:
            self.in_dialog = False

    def update_connection(self):
        self.codex_controls.pack_forget()
        self.gemini_controls.pack_forget()
        if self.store.settings["provider"] == "agy":
            self.gemini_controls.pack(side="left")
            self.auth_button.configure(text="Connect Antigravity", command=self.google_login)
            self.connection_label.configure(text="Antigravity CLI" if self.store.settings["agy_connected"] else "Connect agy")
            return
        if self.store.settings["provider"] == "google":
            self.gemini_controls.pack(side="left")
            self.auth_button.configure(text="Sign in with Google", command=self.google_login)
            self.connection_label.configure(text="Gemini via Google" if self.store.settings["google_account"] else "Sign in to Gemini")
            return
        if self.store.settings["provider"] == "gemini":
            self.auth_button.configure(text="Gemini API key…", command=self.set_gemini_key)
            self.gemini_controls.pack(side="left")
            self.connection_label.configure(text="Gemini key set" if polish.gemini_key() else "Add Gemini key")
            return
        self.codex_controls.pack(side="left")
        ready = bool(self.profile.get())
        self.connection_label.configure(text=connection_label("codex", ready) if ready else "")

    def clean(self):
        text = self.transcript.get("1.0", "end-1c")
        cleaned = clean_transcript(text)
        if cleaned == text:
            self.status.set("No changes needed.")
            return
        self.transcript.edit_separator()
        self.transcript.replace("1.0", "end-1c", cleaned)
        self.transcript.edit_separator()
        self.status.set("Cleaned up. Press Ctrl+Z to undo.")

    def polish_settings(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("AI polish")
        dialog.transient(self.root)
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        settings = self.store.settings
        enabled = tk.BooleanVar(value=settings["polish_enabled"])
        ttk.Checkbutton(frame, text="Polish after dictation", variable=enabled).grid(columnspan=2, sticky="w")
        ttk.Label(frame, text="Send finished text to the selected provider. Free Gemini requests may be reviewed.",
                  wraplength=490).grid(columnspan=2, sticky="w", pady=8)
        names = {v[0]: k for k, v in polish.PROVIDERS.items()}
        provider = ttk.Combobox(frame, values=list(names), state="readonly")
        provider.set(polish.PROVIDERS[settings["polish_provider"]][0])
        model = ttk.Entry(frame)
        model.insert(0, settings["polish_model"])
        url = tk.StringVar(value=settings["polish_url"])
        base = ttk.Entry(frame, textvariable=url)
        effort = ttk.Combobox(frame, values=polish.EFFORTS, state="readonly")
        effort.set(settings["polish_effort"])
        key = ttk.Entry(frame, show="*")
        url.trace_add("write", lambda *_: key.delete(0, "end"))
        prompt = tk.Text(frame, wrap="word", width=48, height=11)
        prompt.insert("1.0", settings["polish_prompt"] or polish.PROMPT)
        for i, (title, field) in enumerate([
            ("Provider", provider), ("Custom base URL", base), ("Model ID", model),
            ("Reasoning effort", effort), ("API key (session only)", key), ("Editing prompt", prompt),
        ], 2):
            ttk.Label(frame, text=title).grid(row=i, column=0, sticky="w", padx=(0, 12))
            field.grid(row=i, column=1, sticky="ew", pady=4)

        def change(event=None):
            name = names[provider.get()]
            base.configure(state="normal" if name == "custom" else "disabled")
            if event:
                _, _, suggestion, default = polish.PROVIDERS[name]
                model.delete(0, "end")
                model.insert(0, suggestion)
                effort.set(default)
                key.delete(0, "end")

        def save():
            instructions = prompt.get("1.0", "end-1c").strip()
            values = dict(polish_enabled=enabled.get(), polish_provider=names[provider.get()],
                          polish_url=url.get().strip() if names[provider.get()] == "custom" else settings["polish_url"],
                          polish_model=model.get().strip(),
                          polish_effort=effort.get(), polish_prompt="" if instructions == polish.PROMPT else instructions)
            try:
                polish.prepare(values, key.get().strip())
                self.store.update(values)
                self.update_connection()
            except (OSError, ValueError) as error:
                messagebox.showerror("AI polish", str(error), parent=dialog)
                return
            dialog.destroy()

        change()
        provider.bind("<<ComboboxSelected>>", change)
        ttk.Label(frame, text="Leave the prompt blank to restore the default.").grid(columnspan=2, sticky="w")
        ttk.Button(frame, text="Save changes", command=save).grid(columnspan=2, sticky="e", pady=8)
        self.in_dialog = True
        try:
            dialog.grab_set()
            dialog.wait_window()
        finally:
            self.in_dialog = False

    def dictionary(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Dictionary")
        dialog.transient(self.root)
        frame = ttk.Frame(dialog, padding=20)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Dictionary", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Correct whole phrases on this device before saving a transcript.",
                  style="Subtle.TLabel").pack(anchor="w", pady=(4, 12))
        fields = ttk.Frame(frame)
        fields.pack(fill="x")
        entries = []
        for title in ("When you see", "Replace with"):
            col = ttk.Frame(fields)
            col.pack(side="left", fill="x", expand=True, padx=(0, 10))
            ttk.Label(col, text=title).pack(anchor="w")
            field = ttk.Entry(col, width=18)
            field.pack(fill="x")
            entries.append(field)
        rules = ttk.Treeview(frame, columns=("before", "after"), show="headings", height=7, selectmode="browse")
        rules.heading("before", text="Original")
        rules.heading("after", text="Correction")
        rules.pack(fill="both", expand=True, pady=12)
        message = ttk.Label(frame, style="Subtle.TLabel")
        message.pack(side="left")

        def render():
            rules.delete(*rules.get_children())
            for key, value in self.store.settings["dictionary"].items():
                rules.insert("", "end", values=(key, value))

        def save(remove=False):
            terms = self.store.settings["dictionary"].copy()
            if remove:
                if not rules.selection():
                    return
                del terms[rules.set(rules.selection()[0], "before")]
            else:
                source, target = (entry.get().strip() for entry in entries)
                if not source or not target or max(len(source), len(target)) > 100:
                    message.configure(text="Enter 1–100 characters in each field.")
                    return
                terms = {k: v for k, v in terms.items() if k.casefold() != source.casefold()}
                terms[source] = target
            if not self.save_setting("dictionary", terms):
                message.configure(text="Couldn’t save the dictionary.")
                return
            for entry in entries:
                entry.delete(0, "end")
            message.configure(text="Rule removed." if remove else "Rule saved.")
            render()

        ttk.Button(fields, text="Save rule", command=save, style="Primary.TButton").pack(side="left", anchor="s")
        ttk.Button(frame, text="Remove selected", command=lambda: save(True)).pack(side="right")
        render()
        self.in_dialog = True
        try:
            dialog.grab_set()
            entries[0].focus_set()
            dialog.bind("<Escape>", lambda _: dialog.destroy())
            dialog.wait_window()
        finally:
            self.in_dialog = False

    def sign_codex(self):
        self.status.set(self.open_cli("codex", ["login"], "Codex"))

    def open_cli(self, program, args, title):
        binary = shutil.which(program)
        if not binary:
            return f"Install the {title} CLI, then choose the sign-in file."
        try:
            subprocess.Popen(["cmd", "/c", "start", "", binary, *args])
        except OSError:
            return f"Revoice couldn’t open {title}. Choose the sign-in file instead."
        return f"Finish signing in with {title}, then choose that profile."

    def choose_profile(self):
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        title = "Choose Codex auth.json"
        self.in_dialog = True
        try:
            path = filedialog.askopenfilename(
                parent=self.root, title=title,
                initialdir=home if home.is_dir() else Path.home(),
                filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            )
        finally:
            self.in_dialog = False
        if path:
            try:
                codex_token(path)
            except ValueError as error:
                self.status.set(str(error))
                return
            self.profile.set(path)
            self.save_setting("codex_auth", path)
            self.update_connection()

    def save_setting(self, key, value):
        old = self.store.settings[key]
        try:
            self.store.set(key, value)
            return True
        except OSError:
            self.store.settings[key] = old
            self.status.set("Couldn’t save the setting to disk.")

    def toggle(self):
        if self.in_dialog:
            return
        if self.state == "idle":
            try:
                if self.store.settings["provider"] == "agy":
                    if not self.store.settings["agy_connected"]:
                        raise ValueError("Connect Antigravity first.")
                    key = agy.executable()
                elif self.store.settings["provider"] == "google":
                    key = google_auth.selected(self.store.settings)
                elif self.store.settings["provider"] == "gemini":
                    key = polish.gemini_key()
                    if not key:
                        raise ValueError("Add a Gemini API key for this session.")
                else:
                    key = codex_token(self.profile.get())
                self.generation += 1
                generation = self.generation
                recording = self.recording_factory(
                    self.store.settings.copy(), key,
                    lambda kind, *values: self.events.put(("speech", generation, kind, values)),
                )
                recording.start()
            except (SpeechError, ValueError, ImportError) as error:
                self.status.set(str(error))
                return
            self.recording = recording
            self.before_recording = self.transcript.get("1.0", "end-1c")
            self.display("")
            self.set_state("recording", "Listening…")
        elif self.state == "recording":
            self.recording.stop()
            self.set_state("processing", "Finishing dictation…")

    def set_state(self, state, message):
        self.state = state
        self.status.set(message)
        self.record_button.configure(text="Stop recording" if state == "recording" else
                                     "Transcribing…" if state == "processing" else "Start recording",
                                     style="Stop.TButton" if state == "recording" else "Record.TButton",
                                     state="disabled" if state == "processing" else "normal")
        self.transcript.configure(state="normal" if state == "idle" else "disabled")
        self.history.configure(state="readonly" if state == "idle" else "disabled")
        self.clean_button.configure(state="normal" if state == "idle" else "disabled")
        if state == "idle":
            self.cancel_button.pack_forget()
            self.before_recording = ""
        else:
            self.cancel_button.pack(side="left", padx=(10, 0))

    def cancel(self):
        self.generation += 1
        if self.recording:
            self.recording.cancel()
            self.recording = None
            self.display(self.before_recording)
        self.set_state("idle", "Dictation cancelled.")

    def poll(self):
        while not self.events.empty():
            kind, *values = self.events.get()
            if kind == "hotkey":
                self.toggle()
            elif kind == "shortcut":
                self.shortcut.set(values[0])
            elif kind == "google":
                self.in_dialog = False
                self.provider.configure(state="readonly")
                self.auth_button.configure(state="normal")
                settings, error = values
                if settings:
                    try:
                        self.store.update(settings)
                    except OSError:
                        error = "Couldn’t save the Google account selection."
                self.status.set(error or "Google sign-in complete.")
                self.update_connection()
            elif kind == "speech":
                self.finish(*values)
        self.poll_timer = self.root.after(35, self.poll)

    def finish(self, generation, kind, values):
        if generation != self.generation or self.recording is None:
            return
        if kind == "polishing":
            self.status.set("Polishing text…")
            return
        if kind == "partial":
            if self.state == "recording" and values and isinstance(values[0], str):
                self.display(values[0])
            return
        if kind not in ("error", "result"):
            return
        message = values[0] if kind == "error" else "Transcript ready to copy."
        if kind == "error":
            self.recording.cancel()
        self.recording = None
        transcript = values[1:] if kind == "error" else values
        if transcript:
            text, duration = transcript[:2]
            original, warning = transcript[2:] or (None, "")
            if warning:
                message = "Using original. " + warning
            self.display(text)
            try:
                self.store.add(text, duration, original=original)
            except OSError:
                message += " Couldn’t save to the library."
            else:
                if self.store.settings["save_history"]:
                    message += " Saved in your library for 3 days."
            self.refresh_history()
            if kind == "error":
                message += " Partial text is ready to copy."
        else:
            self.display(self.before_recording)
        self.set_state("idle", message)

    def display(self, text):
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.insert("1.0", text)
        self.transcript.edit_reset()
        if self.state != "idle":
            self.transcript.configure(state="disabled")

    def copy(self):
        text = self.transcript.get("1.0", "end-1c")
        if text:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(text)
            except tk.TclError:
                self.status.set("Couldn’t copy. Try again or select the text to copy it.")
            else:
                self.status.set("Transcript copied.")

    def refresh_history(self):
        self.clear_button.configure(state="normal" if self.store.history else "disabled")
        self.library_texts = []
        titles = []
        for index, row in enumerate(self.store.history, 1):
            for field in ("text", "original"):
                if field in row:
                    self.library_texts.append(row[field])
                    prefix = "Original · " if field == "original" else ""
                    titles.append(f"{index}. {prefix}{' '.join(row[field].split())[:56]}")
        self.history.configure(values=titles)
        self.history.set("Text library" if self.store.history else "Library is empty")

    def load_history(self, _event):
        index = self.history.current()
        if index >= 0:
            self.display(self.library_texts[index])

    def clear_history(self):
        self.in_dialog = True
        try:
            confirmed = messagebox.askyesno("Clear library", "Delete saved Revoice text? Audio is never stored.", parent=self.root)
        finally:
            self.in_dialog = False
        if confirmed:
            try:
                self.store.clear()
            except OSError:
                self.status.set("Couldn’t clear the saved history.")
            self.refresh_history()

    def close(self):
        self.root.after_cancel(self.poll_timer)
        self.cancel()
        self.desktop.close()
        self.root.destroy()


def main():
    if os.name != "nt":
        raise SystemExit("This launcher is for Windows. On Linux, run ./revoice.")
    with single_instance() as primary:
        if not primary:
            messagebox.showinfo("Revoice", "Revoice is already running.")
            return
        data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Revoice"
        root = tk.Tk()
        Dashboard(root, Store(data / "settings.json", data / "history.json"))
        root.mainloop()


if __name__ == "__main__":
    main()
