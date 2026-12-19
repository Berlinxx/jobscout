"""BYOK Settings modal: store the NVIDIA API key locally, never in the repo."""

import queue
import threading
import tkinter as tk

import customtkinter as ctk
import requests

from jobscout import ai_filter, paths
from jobscout.ui import theme

SOURCE_CHOICES = (
    ("remotive", "Remotive"),
    ("jobicy", "Jobicy"),
    ("himalayas", "Himalayas"),
    ("remoteok", "RemoteOK"),
    ("themuse", "The Muse"),
    ("arbeitnow", "Arbeitnow"),
    ("jsearch", "JSearch (key)"),
    ("adzuna", "Adzuna (key)"),
    ("jooble", "Jooble (key)"),
)
OPTIONAL_KEY_FIELDS = (
    ("jsearch_api_key", "JSearch (OpenWeb Ninja API Key)", "Free 200 req/month key from app.openwebninja.com. Stored locally in config.json only."),
    ("adzuna_app_id", "Adzuna App ID", "Optional free-tier Adzuna App ID."),
    ("adzuna_app_key", "Adzuna App Key", "Optional free-tier Adzuna App Key."),
    ("jooble_api_key", "Jooble API Key", "Optional free-tier Jooble API key."),
    ("themuse_api_key", "The Muse API Key (optional)", "Optional key to raise The Muse rate limit."),
)
KEYED_SOURCES = {"jsearch", "adzuna", "jooble"}
BOARD_CHOICES = (
    ("greenhouse", "Greenhouse"),
    ("lever", "Lever"),
    ("ashby", "Ashby"),
)


def _split_slugs(raw):
    values = []
    seen = set()
    for part in str(raw or "").replace(";", ",").replace("\n", ",").split(","):
        slug = part.strip()
        key = slug.lower()
        if slug and key not in seen:
            values.append(slug)
            seen.add(key)
    return values


def _config_location():
    try:
        return str(paths.get_config_path())
    except Exception:
        return "%LOCALAPPDATA%\\JobScout\\config.json"


class SettingsModal:
    """Owns the Settings window lifecycle for a JobScout main window."""

    def __init__(self, app):
        self.app = app
        self.window = None
        self.key_var = None
        self.status_var = None
        self.source_vars = {}
        self.board_vars = {}
        self.extra_key_vars = {}
        self.extra_key_entries = {}
        self._extra_shown = False
        self._shown = False
        self._testing = False
        self._test_queue = None
        self._test_after = None

    def open(self):
        if self.window is not None:
            try:
                if self.window.winfo_exists():
                    self.window.lift()
                    self.window.focus_force()
                    return
            except tk.TclError:
                pass
            self.window = None

        window = ctk.CTkToplevel(self.app.root)
        window.title("Settings")
        window.configure(fg_color=theme.BG)
        window.transient(self.app.root)
        window.resizable(True, True)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _event: self.close())
        self.window = window

        body = ctk.CTkScrollableFrame(window, fg_color=theme.PANEL, corner_radius=theme.CARD_RADIUS)
        body.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            body, text="Settings", font=theme.TITLE_FONT,
            text_color=theme.TEXT, anchor="w",
        ).pack(fill="x", padx=18, pady=(16, 2))
        ctk.CTkLabel(
            body,
            text="Bring your own NVIDIA API key for AI filter building.",
            font=theme.FONT, text_color=theme.MUTED, anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 14))

        ctk.CTkLabel(
            body, text="NVIDIA API Key", font=theme.HEADING_FONT,
            text_color=theme.TEXT, anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 6))

        entry_row = ctk.CTkFrame(body, fg_color="transparent")
        entry_row.pack(fill="x", padx=18)
        entry_row.columnconfigure(0, weight=1)

        self.key_var = tk.StringVar()
        self.key_entry = ctk.CTkEntry(
            entry_row, textvariable=self.key_var, show="*",
            height=36, font=theme.FONT, fg_color=theme.INPUT, border_color=theme.BORDER,
            text_color=theme.TEXT, placeholder_text="nvapi-...",
        )
        self.key_entry.grid(row=0, column=0, sticky="ew")

        self.reveal_button = ctk.CTkButton(
            entry_row, text="Show", width=72, height=36, font=theme.FONT,
            fg_color=theme.INPUT, hover_color=theme.BORDER,
            text_color=theme.TEXT, command=self._toggle_reveal,
        )
        self.reveal_button.grid(row=0, column=1, padx=(8, 0))

        self.test_button = ctk.CTkButton(
            entry_row, text="Test Key", width=88, height=36, font=theme.FONT,
            fg_color=theme.INPUT, hover_color=theme.BORDER,
            text_color=theme.TEXT, command=self.test_key,
        )
        self.test_button.grid(row=0, column=2, padx=(8, 0))

        ctk.CTkLabel(
            body,
            text=(
                "Stored only on this computer at "
                f"{_config_location()}\n"
                "Manual profiles work without a key. Never share or commit your key."
            ),
            font=theme.FONT, text_color=theme.MUTED,
            anchor="w", justify="left", wraplength=460,
        ).pack(fill="x", padx=18, pady=(10, 12))

        self.status_var = tk.StringVar(value="")
        self.status_label = ctk.CTkLabel(
            body, textvariable=self.status_var, font=theme.FONT,
            text_color=theme.MUTED, anchor="w",
        )
        self.status_label.pack(fill="x", padx=18, pady=(0, 10))

        button_row = ctk.CTkFrame(body, fg_color="transparent")
        button_row.pack(fill="x", padx=18, pady=(0, 16))
        self.clear_button = ctk.CTkButton(
            button_row, text="Clear", width=96, height=36, font=theme.FONT,
            fg_color=theme.INPUT, hover_color=theme.BORDER,
            text_color=theme.DANGER, command=self.clear_key,
        )
        self.clear_button.pack(side="left")
        self.save_button = ctk.CTkButton(
            button_row, text="Save", width=116, height=36, font=theme.HEADING_FONT,
            fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER,
            text_color="#ffffff", command=self.save_key,
        )
        self.save_button.pack(side="right")

        ctk.CTkFrame(body, height=1, fg_color=theme.BORDER).pack(
            fill="x", padx=18, pady=(2, 10)
        )

        ctk.CTkLabel(
            body, text="Job Sources", font=theme.HEADING_FONT,
            text_color=theme.TEXT, anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 2))
        ctk.CTkLabel(
            body, text="Turn scanners on or off. Saved to config.json.",
            font=theme.FONT, text_color=theme.MUTED, anchor="w",
        ).pack(fill="x", padx=18, pady=(0, 6))

        sources_frame = ctk.CTkFrame(body, fg_color="transparent")
        sources_frame.pack(fill="x", padx=18)
        self.source_vars = {}
        for index, (source_key, source_label) in enumerate(SOURCE_CHOICES):
            source_var = tk.BooleanVar(value=True)
            ctk.CTkSwitch(
                sources_frame, text=source_label, variable=source_var,
                font=theme.FONT, text_color=theme.TEXT,
                progress_color=theme.ACCENT,
            ).grid(
                row=index // 2, column=index % 2,
                sticky="w", padx=(0, 30), pady=3,
            )
            self.source_vars[source_key] = source_var

        ctk.CTkLabel(
            body, text="Custom Board Slugs (optional, comma-separated)",
            font=theme.FONT, text_color=theme.MUTED, anchor="w",
        ).pack(fill="x", padx=18, pady=(8, 2))
        self.board_vars = {}
        for board_key, board_label in BOARD_CHOICES:
            board_row = ctk.CTkFrame(body, fg_color="transparent")
            board_row.pack(fill="x", padx=18, pady=2)
            ctk.CTkLabel(
                board_row, text=board_label, width=90, anchor="w",
                font=theme.FONT, text_color=theme.TEXT,
            ).pack(side="left")
            board_var = tk.StringVar()
            ctk.CTkEntry(
                board_row, textvariable=board_var, height=32, font=theme.FONT,
                fg_color=theme.INPUT, border_color=theme.BORDER,
                text_color=theme.TEXT, placeholder_text="slug, slug",
            ).pack(side="left", fill="x", expand=True)
            self.board_vars[board_key] = board_var

        ctk.CTkFrame(body, height=1, fg_color=theme.BORDER).pack(
            fill="x", padx=18, pady=(10, 8)
        )
        extra_header = ctk.CTkFrame(body, fg_color="transparent")
        extra_header.pack(fill="x", padx=18, pady=(0, 4))
        ctk.CTkLabel(
            extra_header, text="Optional Free API Keys (More Jobs)",
            font=theme.HEADING_FONT, text_color=theme.TEXT, anchor="w",
        ).pack(side="left")
        self.extra_reveal_button = ctk.CTkButton(
            extra_header, text="Show", width=64, height=28, font=theme.FONT,
            fg_color=theme.INPUT, hover_color=theme.BORDER,
            text_color=theme.TEXT, command=self._toggle_extra_reveal,
        )
        self.extra_reveal_button.pack(side="right")

        self.extra_key_vars = {}
        self.extra_key_entries = {}
        for key_name, key_label, key_tip in OPTIONAL_KEY_FIELDS:
            krow = ctk.CTkFrame(body, fg_color="transparent")
            krow.pack(fill="x", padx=18, pady=2)
            lbl = ctk.CTkLabel(
                krow, text=key_label, width=190, anchor="w",
                font=theme.FONT, text_color=theme.MUTED,
            )
            lbl.pack(side="left")
            kvar = tk.StringVar()
            kentry = ctk.CTkEntry(
                krow, textvariable=kvar, show="*", height=32, font=theme.FONT,
                fg_color=theme.INPUT, border_color=theme.BORDER,
                text_color=theme.TEXT, placeholder_text="optional",
            )
            kentry.pack(side="left", fill="x", expand=True)
            theme.attach_tooltip(kentry, key_tip)
            theme.attach_tooltip(lbl, key_tip)
            self.extra_key_vars[key_name] = kvar
            self.extra_key_entries[key_name] = kentry

        self.save_sources_button = ctk.CTkButton(
            body, text="Save Job Sources", width=150, height=34,
            font=theme.FONT, fg_color=theme.ACCENT,
            hover_color=theme.ACCENT_HOVER, text_color="#ffffff",
            command=self.save_sources,
        )
        self.save_sources_button.pack(anchor="e", padx=18, pady=(10, 16))

        self._load_key()
        self._load_sources()
        theme.clamp_toplevel(window, 620, 700)
        window.after(60, self._focus)
        return window

    def _focus(self):
        try:
            if self.window is not None and self.window.winfo_exists():
                self.window.lift()
                self.key_entry.focus_set()
        except tk.TclError:
            pass

    def _load_key(self):
        config = {}
        try:
            config = paths.load_config()
        except Exception:
            config = {}
        key = ""
        if isinstance(config, dict):
            raw = config.get("nvidia_api_key")
            key = raw.strip() if isinstance(raw, str) else ""
        self.key_var.set(key)
        self._set_status("A key is saved." if key else "No key saved yet.", theme.MUTED)

    def _config(self):
        try:
            config = paths.load_config()
        except Exception:
            config = {}
        return config if isinstance(config, dict) else {}

    def _load_sources(self):
        config = self._config()
        sources = config.get("job_sources")
        if not isinstance(sources, dict):
            sources = {}
        for source_key, source_var in self.source_vars.items():
            default_on = source_key not in KEYED_SOURCES
            source_var.set(bool(sources.get(source_key, default_on)))

        boards = config.get("custom_boards")
        if not isinstance(boards, dict):
            boards = {}
        for board_key, board_var in self.board_vars.items():
            value = boards.get(board_key)
            if isinstance(value, (list, tuple)):
                board_var.set(", ".join(str(item) for item in value if str(item).strip()))
            else:
                board_var.set(str(value or ""))

        for key_name, key_var in self.extra_key_vars.items():
            raw = config.get(key_name)
            key_var.set(raw.strip() if isinstance(raw, str) else "")

    def save_sources(self):
        config = self._config()
        sources = {
            key: (key not in KEYED_SOURCES)
            for key in (
                "remotive", "jobicy", "himalayas", "remoteok",
                "themuse", "arbeitnow", "jsearch", "adzuna", "jooble",
                "greenhouse", "lever", "ashby",
            )
        }
        existing = config.get("job_sources")
        if isinstance(existing, dict):
            for key, value in existing.items():
                if key in sources:
                    sources[key] = bool(value)
        for source_key, source_var in self.source_vars.items():
            sources[source_key] = bool(source_var.get())
        config["job_sources"] = sources

        boards = {}
        existing_boards = config.get("custom_boards")
        if isinstance(existing_boards, dict):
            boards.update(existing_boards)
        for board_key, board_var in self.board_vars.items():
            boards[board_key] = _split_slugs(board_var.get())
        config["custom_boards"] = boards

        for key_name, key_var in self.extra_key_vars.items():
            value = str(key_var.get() or "").strip()
            if value:
                config[key_name] = value
            else:
                config.pop(key_name, None)

        try:
            paths.save_config(config)
        except Exception as exc:
            self._set_status(f"Could not save job sources: {exc}", theme.DANGER)
            return
        self._set_status("Job sources saved.", theme.SUCCESS)
        try:
            self.app._set_message("Job sources saved.", theme.SUCCESS)
        except Exception:
            pass

    def test_key(self):
        if self._testing:
            return
        key = str(self.key_var.get() or "").strip()
        if not key:
            key = str(self._config().get("nvidia_api_key") or "").strip()
        if not key:
            self._set_status("Enter or save an API key first.", theme.WARNING)
            return
        window = self.window
        if window is None:
            return
        self._testing = True
        try:
            self.test_button.configure(state="disabled")
        except tk.TclError:
            self._testing = False
            return
        self._set_status("Testing key…", theme.MUTED)
        result_queue = queue.Queue()
        self._test_queue = result_queue

        def worker():
            try:
                response = requests.post(
                    ai_filter.URL,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": ai_filter.MODEL,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 1,
                        "stream": False,
                    },
                    timeout=(10, 25),
                )
                result_queue.put(("status", int(response.status_code)))
            except Exception as exc:
                result_queue.put(("error", exc.__class__.__name__))

        try:
            threading.Thread(
                target=worker, daemon=True, name="JobScoutKeyTest"
            ).start()
        except Exception as exc:
            self._testing = False
            self._test_queue = None
            self.test_button.configure(state="normal")
            self._set_status(f"Could not start key test: {exc}", theme.DANGER)
            return
        try:
            self._test_after = window.after(100, self._poll_test)
        except tk.TclError:
            self._testing = False
            self._test_queue = None

    def _poll_test(self):
        self._test_after = None
        result_queue = self._test_queue
        if result_queue is None:
            return
        try:
            kind, value = result_queue.get_nowait()
        except queue.Empty:
            window = self.window
            try:
                if window is not None and window.winfo_exists():
                    self._test_after = window.after(100, self._poll_test)
            except tk.TclError:
                pass
            return

        self._testing = False
        self._test_queue = None
        try:
            if self.window is not None and self.window.winfo_exists():
                self.test_button.configure(state="normal")
        except tk.TclError:
            pass

        if kind == "status":
            if value == 200:
                self._set_status("Valid", theme.SUCCESS)
            elif value in (401, 403):
                self._set_status("Invalid key", theme.DANGER)
            else:
                self._set_status(f"Could not verify (HTTP {value})", theme.WARNING)
        else:
            self._set_status(f"Could not reach NVIDIA ({value})", theme.DANGER)

    def _toggle_reveal(self):
        self._shown = not self._shown
        try:
            self.key_entry.configure(show="" if self._shown else "*")
            self.reveal_button.configure(text="Hide" if self._shown else "Show")
        except tk.TclError:
            pass

    def _toggle_extra_reveal(self):
        self._extra_shown = not self._extra_shown
        show_char = "" if self._extra_shown else "*"
        for entry in self.extra_key_entries.values():
            try:
                entry.configure(show=show_char)
            except tk.TclError:
                pass
        try:
            self.extra_reveal_button.configure(text="Hide" if self._extra_shown else "Show")
        except tk.TclError:
            pass

    def _set_status(self, message, color=theme.MUTED):
        try:
            self.status_var.set(str(message or ""))
            self.status_label.configure(text_color=color)
        except tk.TclError:
            pass

    def save_key(self):
        value = str(self.key_var.get() or "").strip()
        try:
            config = paths.load_config()
            if not isinstance(config, dict):
                config = {}
            if value:
                config["nvidia_api_key"] = value
            else:
                config.pop("nvidia_api_key", None)
            paths.save_config(config)
        except Exception as exc:
            self._set_status(f"Could not save the key: {exc}", theme.DANGER)
            return
        self._set_status("Saved locally." if value else "Key cleared.", theme.SUCCESS)
        try:
            self.app._set_message(
                "NVIDIA key saved." if value else "NVIDIA key cleared.", theme.SUCCESS
            )
        except Exception:
            pass

    def clear_key(self):
        try:
            config = paths.load_config()
            if not isinstance(config, dict):
                config = {}
            config.pop("nvidia_api_key", None)
            paths.save_config(config)
        except Exception as exc:
            self._set_status(f"Could not clear the key: {exc}", theme.DANGER)
            return
        self.key_var.set("")
        self._set_status("Key cleared. Manual profiles still work.", theme.SUCCESS)
        try:
            self.app._set_message("NVIDIA key cleared.", theme.MUTED)
        except Exception:
            pass

    def close(self):
        window = self.window
        self.window = None
        after_id = self._test_after
        self._test_after = None
        self._testing = False
        self._test_queue = None
        if after_id is not None:
            try:
                window.after_cancel(after_id)
            except (tk.TclError, AttributeError):
                pass
        try:
            if window is not None and window.winfo_exists():
                window.destroy()
        except tk.TclError:
            pass
