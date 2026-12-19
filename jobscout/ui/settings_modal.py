"""BYOK Settings modal: store the NVIDIA API key locally, never in the repo."""

import tkinter as tk

import customtkinter as ctk

from jobscout import paths
from jobscout.ui import theme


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
        self._shown = False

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
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _event: self.close())
        self.window = window

        body = ctk.CTkFrame(window, fg_color=theme.PANEL, corner_radius=theme.CARD_RADIUS)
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

        self._load_key()
        theme.clamp_toplevel(window, 540, 420)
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

    def _toggle_reveal(self):
        self._shown = not self._shown
        try:
            self.key_entry.configure(show="" if self._shown else "*")
            self.reveal_button.configure(text="Hide" if self._shown else "Show")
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
        try:
            if window is not None and window.winfo_exists():
                window.destroy()
        except tk.TclError:
            pass
