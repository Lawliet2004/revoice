"""Windows dashboard. Speech providers and transcript storage are shared with Linux."""

import os
import queue
import shutil
import subprocess
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .config import Store, claude_available, claude_token, codex_token, connection_label
from .speech import SpeechError, clean_transcript
from .windows_audio import WindowsRecording
from .windows_desktop import WindowsDesktop, single_instance

PROVIDERS = {"OpenAI API": "openai", "Codex": "codex", "Claude": "claude"}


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
        self.provider = tk.StringVar(value=next(label for label, key in PROVIDERS.items() if key == store.settings["provider"]))
        self.api_key = tk.StringVar(value=os.environ.get("OPENAI_API_KEY", ""))
        self.profile = tk.StringVar(value=store.settings["codex_auth"])
        self.claude_profile = tk.StringVar(value=store.settings["claude_auth"])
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
        self.connection_label = ttk.Label(heading, style="Subtle.TLabel")
        self.connection_label.pack(side="right", padx=15)

        connection = ttk.Frame(main)
        connection.pack(fill="x", pady=16)
        provider = ttk.Combobox(connection, textvariable=self.provider, values=tuple(PROVIDERS),
                                state="readonly", width=15)
        provider.pack(side="left", padx=(0, 10))
        provider.bind("<<ComboboxSelected>>", self.change_provider)
        self.key_label = ttk.Label(connection, text="API key")
        self.api_entry = ttk.Entry(connection, textvariable=self.api_key, show="*", width=24)
        self.api_key.trace_add("write", lambda *_: self.update_connection())
        self.sign_button = ttk.Button(connection)
        self.profile_button = ttk.Button(connection, text="Choose profile…", command=self.choose_profile)
        self.refresh_provider()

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

    def update_connection(self):
        provider = PROVIDERS[self.provider.get()]
        if provider == "openai":
            ready = bool(self.api_key.get().strip())
        elif provider == "claude":
            ready = claude_available(self.claude_profile.get())
        else:
            ready = bool(self.profile.get())
        self.connection_label.configure(text=connection_label(provider, ready) if ready else "")

    def refresh_provider(self):
        for widget in (self.api_entry, self.key_label, self.profile_button, self.sign_button):
            widget.pack_forget()
        provider = PROVIDERS[self.provider.get()]
        if provider == "openai":
            self.key_label.pack(side="left", padx=(6, 8))
            self.api_entry.pack(side="left", fill="x", expand=True)
        else:
            self.sign_button.configure(text=f"Sign in with {self.provider.get()}",
                                       command=self.sign_claude if provider == "claude" else self.sign_codex)
            self.sign_button.pack(side="left", padx=(0, 8))
            self.profile_button.pack(side="left")
        self.update_connection()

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
        self.provider.set("Codex")
        self.change_provider(None)
        self.status.set(self.open_cli("codex", ["login"], "Codex"))

    def sign_claude(self):
        self.provider.set("Claude")
        self.change_provider(None)
        self.status.set(self.open_cli("claude", [], "Claude Code"))

    def open_cli(self, program, args, title):
        binary = shutil.which(program)
        if not binary:
            return f"Install the {title} CLI, then choose the sign-in file."
        try:
            subprocess.Popen(["cmd", "/c", "start", "", binary, *args])
        except OSError:
            return f"Revoice couldn’t open {title}. Choose the sign-in file instead."
        return f"Finish signing in with {title}, then choose that profile."

    def change_provider(self, _event):
        self.save_setting("provider", PROVIDERS[self.provider.get()])
        self.refresh_provider()

    def choose_profile(self):
        provider = PROVIDERS[self.provider.get()]
        claude = provider == "claude"
        if claude:
            home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            title = "Choose Claude credentials"
            reader = claude_token
        else:
            home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            title = "Choose Codex auth.json"
            reader = codex_token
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
                reader(path)
            except ValueError as error:
                self.status.set(str(error))
                return
            if claude:
                self.claude_profile.set(path)
                self.save_setting("claude_auth", path)
            else:
                self.profile.set(path)
                self.save_setting("codex_auth", path)
            self.refresh_provider()

    def save_setting(self, key, value):
        old = self.store.settings[key]
        try:
            self.store.set(key, value)
            return True
        except OSError:
            self.store.settings[key] = old
            self.status.set("Couldn’t save the setting to disk.")

    def credential(self, provider):
        if provider == "codex":
            return codex_token(self.profile.get())
        if provider == "claude":
            return claude_token(self.claude_profile.get())
        key = self.api_key.get().strip()
        if not key:
            raise ValueError("Enter an OpenAI API key before recording.")
        return key

    def toggle(self):
        if self.in_dialog:
            return
        if self.state == "idle":
            provider = PROVIDERS[self.provider.get()]
            try:
                key = self.credential(provider)
                self.generation += 1
                generation = self.generation
                recording = self.recording_factory(
                    {**self.store.settings, "provider": provider}, key,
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
            elif kind == "speech":
                self.finish(*values)
        self.poll_timer = self.root.after(35, self.poll)

    def finish(self, generation, kind, values):
        if generation != self.generation or self.recording is None:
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
            text, duration = transcript
            self.display(text)
            try:
                self.store.add(text, duration)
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
        self.history.configure(values=[f"{index + 1}. {' '.join(row['text'].split())[:56]}"
                                       for index, row in enumerate(self.store.history)])
        self.history.set("Text library" if self.store.history else "Library is empty")

    def load_history(self, _event):
        index = self.history.current()
        if index >= 0:
            self.display(self.store.history[index]["text"])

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
