"""AI / Manual profile modal: upload resume, build filters with AI, manual fallback."""

import json
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from jobscout import ai_filter, db, paths, resume_parser
from jobscout.resume_parser import ResumeParseError
from jobscout.ui import theme


SAMPLE_PROFILE_TEXT = (
    "I am a remote tech virtual assistant with experience building automation workflows "
    "using Zapier, Make.com, and n8n. I work with APIs, webhooks, Google Sheets, data "
    "entry, and CRM tools to streamline business operations. I am looking for remote-only "
    "day-shift work and want to avoid commission-only roles, cold calling, and door-to-door sales."
)

SHIFT_CHOICES = ["Any", "day", "night", "flexible"]


def _split_keywords(raw):
    text = str(raw or "").replace("\n", ",").replace(";", ",")
    items = []
    seen = set()
    for part in text.split(","):
        keyword = part.strip().lower()
        if keyword and keyword not in seen:
            items.append(keyword)
            seen.add(keyword)
    return items


def _current_secret_values():
    secrets = []
    try:
        config = paths.load_config()
        if isinstance(config, dict):
            key = config.get("nvidia_api_key")
            if isinstance(key, str) and key.strip():
                secrets.append(key.strip())
    except Exception:
        pass
    env_key = os.environ.get("NVIDIA_API_KEY")
    if env_key and env_key.strip():
        secrets.append(env_key.strip())
    return secrets


def _redact(message, secrets):
    text = str(message or "")
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


class AiFilterModalController:
    """Owns the AI / Manual profile modal lifecycle for a JobScout main window."""

    def __init__(self, app):
        self.app = app
        self.state = None

    def open(self, profile_name=None):
        app = self.app
        if self.state is not None:
            try:
                if self.state["window"].winfo_exists():
                    self.state["window"].lift()
                    self.state["window"].focus_force()
                    return self.state["window"]
            except tk.TclError:
                pass
            self.state = None

        editing_profile = None
        if profile_name:
            try:
                editing_profile = dict(db.get_profile(profile_name))
            except (Exception, SystemExit):
                editing_profile = None

        modal = ctk.CTkToplevel(app.root)
        modal.title("Edit Profile Filters" if editing_profile else "New / Upload Resume")
        modal.configure(fg_color=theme.BG)
        modal.transient(app.root)
        modal.resizable(True, True)
        modal.minsize(680, 720)
        modal.protocol("WM_DELETE_WINDOW", self.close)
        modal.bind("<Escape>", lambda _event: self.close())

        state = {
            "window": modal,
            "filters": None,
            "after_id": None,
            "deadline": None,
            "editing_profile": editing_profile,
            "original_name": str((editing_profile or {}).get("name", "") or ""),
            "mode": None,
            "queue": None,
        }
        self.state = state

        frame = ctk.CTkFrame(modal, fg_color=theme.BG)
        frame.pack(fill="both", expand=True, padx=18, pady=16)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=3)
        frame.rowconfigure(5, weight=2)

        ctk.CTkLabel(
            frame,
            text="EDIT PROFILE FILTERS" if editing_profile else "NEW / UPLOAD RESUME",
            font=theme.TITLE_FONT, text_color=theme.TEXT, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            frame,
            text="Upload or paste a resume and job goals, build filters with AI, then tweak them in Custom Settings.",
            font=theme.FONT, text_color=theme.MUTED, anchor="w",
            justify="left", wraplength=760,
        ).grid(row=1, column=0, sticky="w", pady=(4, 10))

        tabview = ctk.CTkTabview(
            frame, fg_color=theme.PANEL, corner_radius=theme.CARD_RADIUS,
            segmented_button_fg_color=theme.INPUT,
            segmented_button_selected_color=theme.ACCENT,
            segmented_button_selected_hover_color=theme.ACCENT_HOVER,
            segmented_button_unselected_color=theme.INPUT,
            segmented_button_unselected_hover_color=theme.BORDER,
            text_color=theme.TEXT, border_width=1, border_color=theme.BORDER,
        )
        tabview.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        tab_resume = tabview.add("Resume / AI")
        tab_custom = tabview.add("Custom Settings")
        tabview.set("Resume / AI")
        self.tabview = tabview

        # ------------------------------------------------ Tab 1: Resume / AI
        tab_resume.grid_columnconfigure(0, weight=1)
        tab_resume.grid_rowconfigure(2, weight=1)

        resume_top = ctk.CTkFrame(tab_resume, fg_color="transparent")
        resume_top.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        resume_top.columnconfigure(1, weight=1)
        self.upload_button = ctk.CTkButton(
            resume_top, text="Upload Resume (.pdf / .docx / .txt)", width=250, height=34,
            fg_color=theme.INPUT, hover_color=theme.BORDER, text_color=theme.TEXT,
            command=self.upload_resume,
        )
        self.upload_button.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            resume_top, text="Resume or job goals", font=theme.FONT,
            text_color=theme.MUTED, anchor="e",
        ).grid(row=0, column=1, sticky="e")

        input_text = ctk.CTkTextbox(
            tab_resume, height=170, wrap="word", font=theme.FONT,
            fg_color=theme.INPUT, text_color=theme.TEXT,
            border_color=theme.BORDER, border_width=1, corner_radius=8,
        )
        input_text.grid(row=2, column=0, sticky="nsew", padx=12, pady=(0, 8))

        resume_buttons = ctk.CTkFrame(tab_resume, fg_color="transparent")
        resume_buttons.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))
        self.sample_button = ctk.CTkButton(
            resume_buttons, text="Load Sample", width=120, height=34,
            fg_color=theme.INPUT, hover_color=theme.BORDER, text_color=theme.TEXT,
            command=lambda: self._load_sample(state),
        )
        self.sample_button.pack(side="left")
        self.build_button = ctk.CTkButton(
            resume_buttons, text="Build Filters with AI", width=170, height=34,
            fg_color=theme.ACCENT, hover_color=theme.ACCENT_HOVER, text_color="#ffffff",
            command=self.build_filters,
        )
        self.build_button.pack(side="left", padx=(8, 0))

        # --------------------------------------------- Tab 2: Custom Settings
        tab_custom.grid_columnconfigure(1, weight=1)
        tab_custom.grid_rowconfigure(6, weight=1)

        def custom_label(text, row, sticky="w", pady=5):
            ctk.CTkLabel(
                tab_custom, text=text, font=theme.FONT,
                text_color=theme.MUTED, anchor=sticky,
            ).grid(row=row, column=0, sticky=sticky, padx=(12, 8), pady=pady)

        custom_label("Profile Name", 0)
        self.name_var = tk.StringVar()
        self.name_entry = ctk.CTkEntry(
            tab_custom, textvariable=self.name_var, height=34, fg_color=theme.INPUT,
            border_color=theme.BORDER, text_color=theme.TEXT,
            placeholder_text="e.g. Tech VA - Remote",
        )
        self.name_entry.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=5)

        custom_label("Include Keywords", 1)
        self.include_var = tk.StringVar()
        self.include_entry = ctk.CTkEntry(
            tab_custom, textvariable=self.include_var, height=34, fg_color=theme.INPUT,
            border_color=theme.BORDER, text_color=theme.TEXT,
            placeholder_text="comma-separated, e.g. virtual assistant, automation",
        )
        self.include_entry.grid(row=1, column=1, sticky="ew", padx=(0, 12), pady=5)

        custom_label("Exclude Keywords", 2)
        self.exclude_var = tk.StringVar()
        self.exclude_entry = ctk.CTkEntry(
            tab_custom, textvariable=self.exclude_var, height=34, fg_color=theme.INPUT,
            border_color=theme.BORDER, text_color=theme.TEXT,
            placeholder_text="comma-separated, e.g. commission only, cold calling",
        )
        self.exclude_entry.grid(row=2, column=1, sticky="ew", padx=(0, 12), pady=5)

        self.remote_var = tk.BooleanVar(value=True)
        self.remote_switch = ctk.CTkSwitch(
            tab_custom, text="Remote-only", variable=self.remote_var, font=theme.FONT,
            text_color=theme.TEXT, progress_color=theme.ACCENT,
        )
        self.remote_switch.grid(
            row=3, column=0, columnspan=2, sticky="w", padx=12, pady=(8, 5)
        )

        custom_label("Shift", 4)
        self.shift_var = tk.StringVar(value="Any")
        self.shift_menu = ctk.CTkOptionMenu(
            tab_custom, values=SHIFT_CHOICES, variable=self.shift_var, width=140, height=34,
            fg_color=theme.INPUT, button_color=theme.INPUT, button_hover_color=theme.BORDER,
            text_color=theme.TEXT, dropdown_fg_color=theme.PANEL,
            dropdown_hover_color=theme.BORDER, dropdown_text_color=theme.TEXT,
        )
        self.shift_menu.grid(row=4, column=1, sticky="w", padx=(0, 12), pady=5)

        ctk.CTkLabel(
            tab_custom, text="Notes / Summary for AI", font=theme.FONT,
            text_color=theme.MUTED, anchor="nw",
        ).grid(row=5, column=0, sticky="nw", padx=(12, 8), pady=(8, 2))
        notes_box = ctk.CTkTextbox(
            tab_custom, height=110, wrap="word", font=theme.FONT,
            fg_color=theme.INPUT, text_color=theme.TEXT,
            border_color=theme.BORDER, border_width=1, corner_radius=8,
        )
        notes_box.grid(row=6, column=0, columnspan=2, sticky="nsew", padx=12, pady=(2, 8))
        ctk.CTkFrame(tab_custom, fg_color="transparent", height=4).grid(
            row=7, column=0, columnspan=2
        )

        # ---------------------------------------------- Bottom status / save
        status_var = tk.StringVar(
            value="Upload a resume, paste text, or fill in Custom Settings manually."
        )
        status_label = ctk.CTkLabel(
            frame, textvariable=status_var, font=theme.FONT, text_color=theme.MUTED,
            anchor="w", justify="left", wraplength=760,
        )
        status_label.grid(row=3, column=0, sticky="ew", pady=(0, 6))

        preview_header = ctk.CTkFrame(frame, fg_color="transparent")
        preview_header.grid(row=4, column=0, sticky="ew", pady=(0, 4))
        preview_header.columnconfigure(0, weight=1)
        ctk.CTkLabel(
            preview_header, text="FILTER PREVIEW", font=theme.HEADING_FONT,
            text_color=theme.MUTED, anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.save_button = ctk.CTkButton(
            preview_header, text="Save & Apply", width=140, height=36,
            fg_color=theme.SUCCESS, hover_color="#16a34a", text_color="#04130a",
            font=theme.HEADING_FONT, command=self.save_filters,
        )
        self.save_button.grid(row=0, column=1, sticky="e")

        preview_text = ctk.CTkTextbox(
            frame, height=110, wrap="word", font=theme.MONO_FONT,
            fg_color=theme.PANEL, text_color=theme.TEXT,
            border_color=theme.BORDER, border_width=1, corner_radius=8,
        )
        preview_text.grid(row=5, column=0, sticky="nsew")
        preview_text.configure(state="disabled")

        state.update({
            "input": input_text,
            "preview": preview_text,
            "status_var": status_var,
            "status_label": status_label,
            "tabview": tabview,
            "notes": notes_box,
        })

        if editing_profile:
            self._prefill_from_profile(state, editing_profile)
        elif app.profile:
            self.name_var.set("")

        theme.clamp_toplevel(modal, 840, 880)
        modal.after(60, lambda: self._focus_modal(state))
        return modal

    def _focus_modal(self, state):
        try:
            if self.state is state and state["window"].winfo_exists():
                state["window"].lift()
                state["input"].focus_set()
        except tk.TclError:
            pass

    def _prefill_from_profile(self, state, profile):
        self.name_var.set(str(profile.get("name", "") or ""))
        self.include_var.set(", ".join(profile.get("include_keywords", []) or []))
        self.exclude_var.set(", ".join(profile.get("exclude_keywords", []) or []))
        self.remote_var.set(bool(profile.get("remote_only", True)))
        shift = str(profile.get("shift_filter", "") or "").strip().lower()
        self.shift_var.set(shift if shift in ("day", "night", "flexible") else "Any")
        notes_box = state.get("notes")
        if notes_box is not None:
            try:
                notes_box.delete("1.0", "end")
                notes_box.insert(
                    "1.0", str(profile.get("summary_for_ai_pack", "") or "")
                )
            except tk.TclError:
                pass

    def select_tab(self, name):
        """Switch the modal tabview between 'Resume / AI' and 'Custom Settings'."""
        state = self.state
        if state is None:
            return False
        tabview = state.get("tabview")
        if tabview is None:
            return False
        try:
            tabview.set(str(name))
            return str(tabview.get()) == str(name)
        except (tk.TclError, ValueError, KeyError):
            return False

    def _load_sample(self, state):
        try:
            state["input"].delete("1.0", "end")
            state["input"].insert("1.0", SAMPLE_PROFILE_TEXT)
            state["input"].focus_set()
            self._set_modal_status(state, "Sample resume/goals loaded.", theme.MUTED)
        except tk.TclError:
            pass

    def upload_resume(self):
        state = self.state
        if state is None:
            return
        try:
            if not state["window"].winfo_exists():
                return
        except tk.TclError:
            return
        path = filedialog.askopenfilename(
            parent=state["window"],
            title="Choose your resume",
            filetypes=[
                ("Resume files", "*.pdf *.docx *.txt"),
                ("PDF", "*.pdf"),
                ("Word document", "*.docx"),
                ("Text file", "*.txt"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self.load_resume_path(path)

    def load_resume_path(self, path):
        """Parse a resume file in a daemon thread; callable directly for tests."""
        state = self.state
        if state is None:
            return
        if state.get("busy"):
            return
        try:
            if not state["window"].winfo_exists():
                return
        except tk.TclError:
            return
        state["busy"] = True
        self.upload_button.configure(state="disabled")
        self._set_modal_status(state, "Reading resume file…", theme.MUTED)
        result_queue = queue.Queue()
        state["queue"] = result_queue
        state["mode"] = "resume"
        state["deadline"] = time.monotonic() + 60

        def worker():
            try:
                text = resume_parser.extract_resume_text(path)
                result_queue.put(("ok", {"text": text, "name": os.path.basename(str(path))}))
            except ResumeParseError as exc:
                result_queue.put(("error", str(exc)))
            except BaseException as exc:
                result_queue.put(("error", f"Could not read that resume file: {exc}"))

        try:
            threading.Thread(target=worker, daemon=True, name="JobScoutResume").start()
        except Exception as exc:
            state["busy"] = False
            state["deadline"] = None
            self.upload_button.configure(state="normal")
            self._set_modal_status(state, f"Could not start resume import: {exc}", theme.DANGER)
            return
        try:
            state["after_id"] = state["window"].after(
                100, lambda: self._poll_result(state)
            )
        except tk.TclError:
            state["busy"] = False
            state["deadline"] = None
            self.upload_button.configure(state="normal")

    def close(self):
        state = self.state
        if state is None:
            return
        self.state = None
        state["deadline"] = None
        modal = state["window"]
        after_id = state.get("after_id")
        if after_id is not None:
            try:
                modal.after_cancel(after_id)
            except tk.TclError:
                pass
        try:
            if modal.winfo_exists():
                modal.destroy()
        except tk.TclError:
            pass

    def _set_modal_status(self, state, message, color):
        try:
            if state["window"].winfo_exists():
                state["status_var"].set(str(message or ""))
                state["status_label"].configure(text_color=color)
        except tk.TclError:
            pass

    def build_filters(self):
        state = self.state
        if state is None:
            return
        try:
            if not state["window"].winfo_exists():
                return
        except tk.TclError:
            return
        if state.get("busy"):
            return
        raw = state["input"].get("1.0", "end-1c")
        if not str(raw or "").strip():
            self._set_modal_status(state, "Paste your resume or job goals first.", theme.WARNING)
            return

        state["filters"] = None
        state["busy"] = True
        self.build_button.configure(state="disabled")
        self._set_modal_status(state, "Asking NVIDIA AI for filters…", theme.MUTED)
        result_queue = queue.Queue()
        state["queue"] = result_queue
        state["mode"] = "ai"
        state["deadline"] = time.monotonic() + 90
        secrets = _current_secret_values()

        def worker():
            try:
                result_queue.put(("ok", ai_filter.build_profile_filters(raw)))
            except BaseException as exc:
                message = _redact(str(exc), secrets)
                result_queue.put(("error", message))

        try:
            threading.Thread(target=worker, daemon=True, name="JobScoutAiFilters").start()
        except Exception as exc:
            state["busy"] = False
            state["deadline"] = None
            self.build_button.configure(state="normal")
            self._set_modal_status(state, f"Could not start AI request: {exc}", theme.DANGER)
            return
        try:
            state["after_id"] = state["window"].after(
                100, lambda: self._poll_result(state)
            )
        except tk.TclError:
            state["busy"] = False
            state["deadline"] = None
            self.build_button.configure(state="normal")

    def _poll_result(self, state):
        modal = state["window"]
        if self.state is not state:
            return
        try:
            if not modal.winfo_exists():
                return
        except tk.TclError:
            return
        state["after_id"] = None
        result_queue = state.get("queue")
        if result_queue is None:
            return
        try:
            result, value = result_queue.get_nowait()
        except queue.Empty:
            if time.monotonic() > state.get("deadline", 0):
                state["deadline"] = None
                state["busy"] = False
                self._finish_busy(state)
                if state.get("mode") == "ai":
                    self._set_modal_status(
                        state, "AI request timed out. Try again or fill in manual fields.",
                        theme.DANGER,
                    )
                else:
                    self._set_modal_status(
                        state, "Resume file took too long to read. Try again.", theme.DANGER
                    )
                return
            try:
                state["after_id"] = modal.after(
                    100, lambda: self._poll_result(state)
                )
            except tk.TclError:
                pass
            return

        state["deadline"] = None
        state["busy"] = False
        self._finish_busy(state)
        mode = state.get("mode")
        state["mode"] = None
        if result != "ok":
            self._set_modal_status(state, str(value), theme.DANGER)
            return

        if mode == "resume":
            text = str((value or {}).get("text", "") or "")
            name = str((value or {}).get("name", "") or "resume")
            state["input"].delete("1.0", "end")
            state["input"].insert("1.0", text)
            self._set_modal_status(
                state, f"Loaded {name} ({len(text)} characters).", theme.SUCCESS
            )
            return

        filters = value if isinstance(value, dict) else {}
        state["filters"] = filters
        if filters.get("profile_name"):
            self.name_var.set(str(filters["profile_name"]))
        self.include_var.set(", ".join(filters.get("include_keywords", []) or []))
        self.exclude_var.set(", ".join(filters.get("exclude_keywords", []) or []))
        self.remote_var.set(bool(filters.get("remote_only", True)))
        shift = str(filters.get("shift_filter", "") or "").strip().lower()
        self.shift_var.set(shift if shift in ("day", "night", "flexible") else "Any")
        notes_box = state.get("notes")
        if notes_box is not None:
            try:
                notes_box.delete("1.0", "end")
                notes_box.insert(
                    "1.0", str(filters.get("summary_for_ai_pack", "") or "")
                )
            except tk.TclError:
                pass
        preview = state["preview"]
        preview.configure(state="normal")
        preview.delete("1.0", "end")
        preview.insert("1.0", json.dumps(filters, indent=2))
        preview.configure(state="disabled")
        self.select_tab("Custom Settings")
        self._set_modal_status(
            state,
            "Filters ready in Custom Settings. Review or tweak them, then Save & Apply.",
            theme.SUCCESS,
        )

    def _finish_busy(self, state):
        try:
            if state["window"].winfo_exists():
                self.build_button.configure(state="normal")
                self.upload_button.configure(state="normal")
        except tk.TclError:
            pass

    def save_filters(self):
        app = self.app
        state = self.state
        if state is None:
            return
        try:
            if not state["window"].winfo_exists():
                return
        except tk.TclError:
            return
        if state.get("busy"):
            return

        filters = state.get("filters") or {}
        name = str(self.name_var.get() or "").strip()
        if not name:
            name = str(filters.get("profile_name", "") or "").strip()
        if not name:
            self._set_modal_status(state, "Enter a profile name before saving.", theme.WARNING)
            self.name_entry.focus_set()
            return

        include = _split_keywords(self.include_var.get())
        if not include and filters.get("include_keywords"):
            include = _split_keywords(", ".join(filters["include_keywords"]))
        exclude = _split_keywords(self.exclude_var.get())
        if not exclude and filters.get("exclude_keywords") and not self.exclude_var.get().strip():
            exclude = _split_keywords(", ".join(filters["exclude_keywords"]))
        remote_only = bool(self.remote_var.get())
        shift_choice = str(self.shift_var.get() or "Any").strip().lower()
        shift = "" if shift_choice in ("any", "") else shift_choice
        if shift not in ("", "day", "night", "flexible"):
            shift = ""

        editing = state.get("editing_profile")
        notes_box = state.get("notes")
        notes_text = ""
        if notes_box is not None:
            try:
                notes_text = str(notes_box.get("1.0", "end-1c") or "").strip()
            except tk.TclError:
                notes_text = ""
        summary = notes_text or str(filters.get("summary_for_ai_pack", "") or "").strip()
        if not summary and isinstance(editing, dict):
            summary = str(editing.get("summary_for_ai_pack", "") or "").strip()

        self.save_button.configure(state="disabled")
        try:
            existing = None
            try:
                existing = db.get_profile(name)
            except (Exception, SystemExit):
                existing = None

            if isinstance(editing, dict):
                original_name = str(editing.get("name", "") or name)
                db.update_profile_filters(
                    original_name,
                    include,
                    exclude,
                    remote_only,
                    shift,
                    summary_for_ai_pack=summary,
                )
                if name != original_name:
                    db.rename_profile(original_name, name)
            elif existing is not None:
                db.update_profile_filters(
                    name,
                    include,
                    exclude,
                    remote_only,
                    shift,
                    summary_for_ai_pack=summary,
                )
            else:
                db.create_profile(
                    name,
                    include,
                    exclude,
                    remote_only,
                    shift,
                    summary_for_ai_pack=summary,
                )
        except Exception as exc:
            self.save_button.configure(state="normal")
            self._set_modal_status(state, str(exc), theme.DANGER)
            return

        self.close()
        try:
            app._on_profile_saved(name)
        except Exception:
            app._load_profiles()
            app._load_jobs()
        try:
            app._set_message(f"Profile “{name}” saved and applied.", theme.SUCCESS)
        except Exception:
            pass
