"""Main JobScout window: matte dark customtkinter layout, filters, sortable tree, threaded scan."""

import os
import queue
import threading
import traceback
import webbrowser
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

from jobscout import db, matcher, paths
from jobscout.scraper import scrape_all
from jobscout.ui import theme
from jobscout.ui.ai_modal import AiFilterModalController
from jobscout.ui.settings_modal import SettingsModal
from jobscout.ui.theme import (
    ACCENT, ACCENT_HOVER, BG, BORDER, DANGER, FONT, INPUT, MUTED,
    PANEL, SUCCESS, TEXT, WARNING,
)

SHIFT_CHOICES = ("Any", "day", "night", "flexible")


def _normalize_shift_value(value):
    shift = str(value or "").strip().lower()
    if shift in ("day", "night", "flexible"):
        return shift
    return "Any"


class JobScoutApp:
    def __init__(self, root):
        self.root = root
        theme.clamp_geometry(self.root)
        self.root.title("JobScout")
        try:
            self.root.configure(fg_color=BG)
        except Exception:
            self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.profile_rows = []
        self.profile = {}
        self.jobs = []
        self._job_total = 0
        self.iid_to_job = {}
        self.filtered_jobs = []
        self.sort_column = "score"
        self.sort_reverse = True
        self._sort_directions = {"score": True}
        self._scan_queue = queue.Queue()
        self._scan_running = False
        self._polling = False
        self._profile_load_guard = False
        self._ai_controller = AiFilterModalController(self)
        self._settings_controller = SettingsModal(self)

        theme.configure_style(self.root)
        self._build_top_bar()
        self._build_filters()
        self._build_workspace()
        self._build_footer()
        self._load_profiles()
        self._load_jobs()
        self._update_sort_headings()

    # ------------------------------------------------------------------ header
    def _build_top_bar(self):
        bar = ctk.CTkFrame(self.root, fg_color=PANEL, corner_radius=0)
        bar.pack(fill="x", padx=12, pady=(12, 6))
        bar.grid_columnconfigure(0, weight=1)
        self.top_bar = bar

        row = ctk.CTkFrame(bar, fg_color="transparent")
        row.grid(row=0, column=0, sticky="ew", padx=14, pady=10)

        ctk.CTkLabel(
            row, text="JobScout", font=theme.TITLE_FONT, text_color=TEXT, anchor="w"
        ).pack(side="left", padx=(0, 12))

        self.counter_var = tk.StringVar(value="0 jobs")
        self.counter_label = ctk.CTkLabel(
            row, textvariable=self.counter_var, font=theme.HEADING_FONT,
            text_color=TEXT, fg_color=INPUT, corner_radius=10, padx=10, pady=4,
        )
        self.counter_label.pack(side="left", padx=(0, 12))

        self.profile_var = tk.StringVar(value="No profiles")
        self.profile_combo = ctk.CTkOptionMenu(
            row, values=["No profiles"], variable=self.profile_var,
            width=210, height=36, dynamic_resizing=False, anchor="w",
            fg_color=INPUT, button_color=INPUT, button_hover_color=BORDER,
            text_color=TEXT, dropdown_fg_color=PANEL,
            dropdown_hover_color=BORDER, dropdown_text_color=TEXT,
            font=FONT, command=lambda _value: self._on_profile_change(),
        )
        self.profile_combo.pack(side="left", padx=(0, 6))

        self.delete_profile_button = ctk.CTkButton(
            row, text="Delete Profile", width=116, height=36,
            fg_color="transparent", hover_color=INPUT, text_color=DANGER,
            border_width=0, font=FONT,
            command=self._delete_selected_profile,
        )
        self.delete_profile_button.pack(side="left", padx=(0, 6))

        self.ai_filter_button = ctk.CTkButton(
            row, text="+ Profile / Resume", width=168, height=36,
            fg_color=INPUT, hover_color=BORDER, text_color=TEXT,
            command=self._open_ai_filter_modal, font=FONT,
        )
        self.ai_filter_button.pack(side="left", padx=(0, 8))

        self.settings_button = ctk.CTkButton(
            row, text="Settings", width=96, height=36,
            fg_color=INPUT, hover_color=BORDER, text_color=TEXT,
            command=self._open_settings, font=FONT,
        )
        self.settings_button.pack(side="left", padx=(0, 8))

        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ctk.CTkLabel(
            row, textvariable=self.status_var, font=FONT,
            text_color=MUTED, anchor="w",
        )
        self.status_label.pack(side="left", padx=(4, 10))

        self.scan_button = ctk.CTkButton(
            row, text="Scan Jobs", width=124, height=36,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff",
            font=theme.HEADING_FONT, command=self._on_scan,
        )
        self.scan_button.pack(side="right")

        self.progress = ctk.CTkProgressBar(
            row, height=8, mode="determinate", width=140,
            fg_color=INPUT, progress_color=ACCENT,
        )
        self.progress.set(0)
        self.progress.pack(side="right", padx=(0, 10))
        self.progress.pack_forget()

    def _open_ai_filter_modal(self):
        self._ai_controller.open()

    def _open_settings(self):
        self._settings_controller.open()

    # ----------------------------------------------------------------- filters
    def _build_filters(self):
        frame = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        frame.pack(fill="x", padx=12, pady=(0, 6))
        frame.grid_columnconfigure(6, weight=1)
        self.filters_frame = frame

        self.remote_var = tk.BooleanVar(value=True)
        self.remote_switch = ctk.CTkSwitch(
            frame, text="Remote-only", variable=self.remote_var,
            onvalue=True, offvalue=False, font=FONT, text_color=TEXT,
            progress_color=ACCENT, button_color=TEXT,
            command=self._refresh_tree,
        )
        self.remote_switch.grid(row=0, column=0, sticky="w", padx=(2, 14), pady=4)

        ctk.CTkLabel(
            frame, text="Shift", font=FONT, text_color=MUTED
        ).grid(row=0, column=1, sticky="w", padx=(0, 6))
        self.shift_var = tk.StringVar(value="Any")
        self.shift_menu = ctk.CTkOptionMenu(
            frame, values=list(SHIFT_CHOICES), variable=self.shift_var,
            width=116, height=36, fg_color=INPUT, button_color=INPUT,
            button_hover_color=BORDER, text_color=TEXT,
            dropdown_fg_color=PANEL, dropdown_hover_color=BORDER,
            dropdown_text_color=TEXT, font=FONT,
            command=lambda _value: self._on_local_filter_change(),
        )
        self.shift_menu.grid(row=0, column=2, sticky="w", padx=(0, 14))
        self.shift_var.trace_add("write", self._on_local_filter_change)

        ctk.CTkLabel(
            frame, text="Exclude keywords", font=FONT, text_color=MUTED
        ).grid(row=0, column=3, sticky="w", padx=(0, 6))
        self.exclude_var = tk.StringVar()
        self.exclude_entry = ctk.CTkEntry(
            frame, textvariable=self.exclude_var, height=36, width=230,
            fg_color=INPUT, border_color=BORDER, text_color=TEXT,
            placeholder_text="comma-separated", font=FONT,
        )
        self.exclude_entry.grid(row=0, column=4, sticky="w", padx=(0, 14))
        self.exclude_var.trace_add("write", self._on_local_filter_change)

        ctk.CTkLabel(
            frame, text="Search", font=FONT, text_color=MUTED
        ).grid(row=0, column=5, sticky="w", padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(
            frame, textvariable=self.search_var, height=36,
            fg_color=INPUT, border_color=BORDER, text_color=TEXT,
            placeholder_text="title, company, keyword…", font=FONT,
        )
        self.search_entry.grid(row=0, column=6, sticky="ew")
        self.search_var.trace_add("write", self._on_local_filter_change)

    # --------------------------------------------------------------- workspace
    def _build_workspace(self):
        self.workspace = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        self.workspace.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        self.split = tk.PanedWindow(
            self.workspace, orient="horizontal", bg=BG, bd=0, relief="flat",
            sashwidth=8, sashrelief="flat", showhandle=False, opaqueresize=True,
        )
        self.split.pack(fill="both", expand=True)

        left = ctk.CTkFrame(self.split, fg_color=PANEL, corner_radius=theme.CARD_RADIUS)
        right = ctk.CTkFrame(self.split, fg_color=PANEL, corner_radius=theme.CARD_RADIUS)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(3, weight=1)

        columns = ("score", "title", "company", "source", "status")
        self.tree = ttk.Treeview(
            left, columns=columns, show="headings", selectmode="browse",
        )
        self.tree.heading("score", text="Score", command=lambda: self._sort_by("score"))
        self.tree.heading("title", text="Title", command=lambda: self._sort_by("title"))
        self.tree.heading("company", text="Company", command=lambda: self._sort_by("company"))
        self.tree.heading("source", text="Source", command=lambda: self._sort_by("source"))
        self.tree.heading("status", text="Status", command=lambda: self._sort_by("status"))
        self.tree.column("score", width=60, minwidth=54, stretch=False, anchor="center")
        self.tree.column("title", width=280, minwidth=150, stretch=True, anchor="w")
        self.tree.column("company", width=170, minwidth=100, stretch=True, anchor="w")
        self.tree.column("source", width=100, minwidth=70, stretch=False, anchor="w")
        self.tree.column("status", width=84, minwidth=68, stretch=False, anchor="center")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8)
        self.tree_scroll = ctk.CTkScrollbar(
            left, orientation="vertical", command=self.tree.yview,
            width=12, fg_color=PANEL, button_color=INPUT, button_hover_color=BORDER,
        )
        self.tree_scroll.grid(row=0, column=1, sticky="ns", padx=(2, 6), pady=8)
        self.tree.configure(yscrollcommand=self.tree_scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # Right-hand job preview card
        self.preview_title_var = tk.StringVar(value="Select a job")
        self.preview_title_label = ctk.CTkLabel(
            right, textvariable=self.preview_title_var, font=theme.TITLE_FONT,
            text_color=TEXT, anchor="w", justify="left", wraplength=420,
        )
        self.preview_title_label.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 2))

        self.preview_company_var = tk.StringVar(value="Pick a job on the left to preview details.")
        self.preview_company_label = ctk.CTkLabel(
            right, textvariable=self.preview_company_var, font=FONT,
            text_color=MUTED, anchor="w", justify="left", wraplength=420,
        )
        self.preview_company_label.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))

        badge_row = ctk.CTkFrame(right, fg_color="transparent")
        badge_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.preview_score_label = ctk.CTkLabel(
            badge_row, text="Score —", font=theme.HEADING_FONT,
            text_color=TEXT, fg_color="#203c61", corner_radius=8, padx=10, pady=3,
        )
        self.preview_score_label.pack(side="left", padx=(0, 8))
        self.preview_source_label = ctk.CTkLabel(
            badge_row, text="Source —", font=FONT,
            text_color=MUTED, anchor="w",
        )
        self.preview_source_label.pack(side="left")

        self.description_text = ctk.CTkTextbox(
            right, wrap="word", font=theme.MONO_FONT, fg_color=INPUT,
            text_color=TEXT, border_width=0, corner_radius=8,
            scrollbar_button_color=INPUT, scrollbar_button_hover_color=BORDER,
        )
        self.description_text.grid(row=3, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self.description_text.configure(state="disabled")

        self.split.add(left, minsize=420, stretch="always")
        self.split.add(right, minsize=300, stretch="always")

        # Empty-state onboarding card (shown when 0 profiles or 0 jobs)
        self.empty_card = ctk.CTkFrame(
            self.workspace, fg_color=PANEL, corner_radius=16,
            border_width=1, border_color=BORDER,
        )
        ctk.CTkLabel(
            self.empty_card, text="Welcome to JobScout", font=theme.TITLE_FONT,
            text_color=TEXT,
        ).pack(padx=34, pady=(26, 6))
        ctk.CTkLabel(
            self.empty_card,
            text=(
                "1. Upload your resume (.pdf / .docx / .txt)   →   "
                "2. Build your filters   →   3. Click Scan Jobs"
            ),
            font=FONT, text_color=MUTED, justify="center", wraplength=620,
        ).pack(padx=34, pady=(0, 16))
        self.empty_upload_button = ctk.CTkButton(
            self.empty_card, text="+ Upload Resume", width=200, height=44,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff",
            font=("Segoe UI", 14, "bold"), command=self._open_ai_filter_modal,
        )
        self.empty_upload_button.pack(padx=34, pady=(0, 12))
        ctk.CTkLabel(
            self.empty_card,
            text="No API key needed — manual profiles work too. Add a key in Settings.",
            font=FONT, text_color=MUTED,
        ).pack(padx=34, pady=(0, 26))
        self._empty_visible = False

    def _update_empty_state(self):
        show = (not self.profile_rows) or (len(self.jobs) == 0)
        try:
            if show and not self._empty_visible:
                self.empty_card.place(relx=0.5, rely=0.5, anchor="center")
                self.empty_card.lift()
                self._empty_visible = True
            elif not show and self._empty_visible:
                self.empty_card.place_forget()
                self._empty_visible = False
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ footer
    def _build_footer(self):
        footer = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        footer.pack(fill="x", padx=12, pady=(0, 12))
        footer.grid_columnconfigure(0, weight=1)
        self.footer = footer

        self.message_var = tk.StringVar(value="Select a job to preview details.")
        self.message_label = ctk.CTkLabel(
            footer, textvariable=self.message_var, font=FONT,
            text_color=MUTED, anchor="w",
        )
        self.message_label.grid(row=0, column=0, sticky="w", padx=(4, 12))

        buttons = ctk.CTkFrame(footer, fg_color="transparent")
        buttons.grid(row=0, column=1, sticky="e")

        def make_button(parent, text, command, width=96, fg=INPUT, hover=BORDER, color=TEXT):
            button = ctk.CTkButton(
                parent, text=text, width=width, height=36, fg_color=fg,
                hover_color=hover, text_color=color, font=FONT, command=command,
            )
            return button

        self.copy_button = make_button(buttons, "Copy for AI", self._copy_for_ai, width=116)
        self.copy_button.pack(side="left", padx=(0, 8))
        self.open_button = make_button(buttons, "Open Link", self._open_link, width=106)
        self.open_button.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(buttons, text="│", text_color=BORDER).pack(side="left", padx=(0, 10))

        self.status_buttons = {}
        for label, status, color in (
            ("New", "new", TEXT),
            ("Saved", "saved", ACCENT),
            ("Applied", "applied", SUCCESS),
            ("Hide", "hidden", MUTED),
        ):
            button = make_button(
                buttons, label, lambda value=status: self._set_status(value),
                width=72, color=color,
            )
            button.pack(side="left", padx=(0, 6))
            self.status_buttons[status] = button

    # ----------------------------------------------------------------- profiles
    def _query_profile_names(self):
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT name FROM profiles ORDER BY name COLLATE NOCASE"
            ).fetchall()
        finally:
            conn.close()
        return [str(row["name"] or "") for row in rows]

    def _load_profiles(self):
        try:
            self.profile_rows = self._query_profile_names()
        except Exception:
            self.profile_rows = []
            self._error("Could not load profiles")
            return
        self.profile_combo.configure(values=self.profile_rows or ["No profiles"])
        self._update_delete_button()
        if not self.profile_rows:
            self.profile = {}
            self.profile_var.set("No profiles")
            self._set_message(
                "No profiles yet. Upload a resume or build a manual profile to get started.",
                WARNING,
            )
            self._update_empty_state()
            return
        selected = self.profile_var.get()
        name = selected if selected in self.profile_rows else self.profile_rows[0]
        self.profile_var.set(name)
        self._apply_selected_profile()

    def _update_delete_button(self):
        try:
            if self.profile_rows:
                self.delete_profile_button.pack(side="left", padx=(0, 6))
            else:
                self.delete_profile_button.pack_forget()
        except Exception:
            pass

    def _apply_selected_profile(self):
        name = str(self.profile_var.get() or "").strip()
        if not name or name not in self.profile_rows:
            self.profile = {}
            return
        try:
            self.profile = dict(db.get_profile(name))
            self._profile_load_guard = True
            self.remote_var.set(bool(self.profile.get("remote_only", True)))
            self.shift_var.set(_normalize_shift_value(self.profile.get("shift_filter", "")))
            self.exclude_var.set("")
            self._profile_load_guard = False
            self._refresh_tree()
        except (Exception, SystemExit):
            self._profile_load_guard = False
            self.profile = {}
            self._error("Could not load the selected profile")

    def _on_profile_change(self, _value=None):
        self._apply_selected_profile()
        self._load_jobs()

    def _on_profile_saved(self, name):
        """Refresh after the AI/manual modal creates or edits a profile."""
        try:
            self.profile_rows = self._query_profile_names()
        except Exception:
            self.profile_rows = []
            self._error("Could not reload profiles")
            return
        self.profile_combo.configure(values=self.profile_rows or ["No profiles"])
        self._update_delete_button()
        if name in self.profile_rows:
            self.profile_var.set(name)
        elif self.profile_rows:
            self.profile_var.set(self.profile_rows[0])
        self._apply_selected_profile()
        self._load_jobs()

    def _delete_selected_profile(self):
        name = str(self.profile_var.get() or "").strip()
        if not name or name not in self.profile_rows:
            self._set_message("Select a profile to delete.", WARNING)
            return
        try:
            confirmed = messagebox.askyesno(
                "Delete Profile",
                f"Delete profile “{name}”?\nThis also removes its scanned jobs.",
                parent=self.root,
            )
        except tk.TclError:
            confirmed = False
        if not confirmed:
            return
        try:
            db.delete_profile(name)
        except Exception as exc:
            self._set_message(str(exc), DANGER)
            return
        self.profile_var.set("")
        self.profile = {}
        self._load_profiles()
        self._load_jobs()
        self._set_message(f"Profile “{name}” deleted.", SUCCESS)

    # --------------------------------------------------------------------- jobs
    def _active_profile_id(self):
        return (self.profile or {}).get("id")

    def _load_jobs(self):
        try:
            profile_id = self._active_profile_id()
            if profile_id is None:
                rows = []
            else:
                loader = getattr(db, "list_jobs_filtered", None)
                if callable(loader):
                    rows = loader(
                        search=None, statuses=None, limit=500,
                        profile_id=profile_id,
                    )
                else:
                    conn = db.get_conn()
                    try:
                        rows = conn.execute(
                            "SELECT * FROM jobs WHERE profile_id = ? "
                            "ORDER BY match_score DESC, found_at DESC LIMIT ?",
                            (profile_id, 500),
                        ).fetchall()
                    finally:
                        conn.close()
            self.jobs = []
            profile = self.profile or {}
            for row in rows:
                job = dict(row)
                try:
                    job["match_score"] = int(matcher.score_job(job, profile))
                except Exception:
                    job["match_score"] = int(job.get("match_score", 0) or 0)
                self.jobs.append(job)
            try:
                self._job_total = db.count_jobs(profile_id=profile_id)
            except Exception:
                self._job_total = len(self.jobs)
            self._refresh_tree()
        except Exception:
            self.jobs = []
            self._job_total = 0
            self.iid_to_job = {}
            self._refresh_tree()
            self._error("Could not load jobs")

    def _refresh_tree(self):
        if not hasattr(self, "tree"):
            return
        selected = self.tree.selection()
        selected_job = self.iid_to_job.get(selected[0]) if selected else None
        selected_key = str((selected_job or {}).get("dedupe_key", "") or "")
        search = str(self.search_var.get() or "").strip().lower()
        exclusions = [
            item.strip().lower()
            for item in str(self.exclude_var.get() or "").split(",")
            if item.strip()
        ]
        shift_choice = str(self.shift_var.get() or "Any").strip().lower()
        shift = "" if shift_choice in ("any", "") else shift_choice
        remote_only = bool(self.remote_var.get())
        visible = []
        for job in self.jobs:
            title = str(job.get("title", "") or "")
            company = str(job.get("company", "") or "")
            source = str(job.get("source", "") or "")
            status = str(job.get("status", "new") or "new")
            location = str(job.get("location", "") or "")
            description = str(job.get("description", "") or "")
            shift_hint = str(job.get("shift_hint", "") or "")
            search_blob = " ".join((title, company, source, location, description, status)).lower()
            if search and search not in search_blob:
                continue
            if remote_only and "remote" not in " ".join((title, location, description)).lower():
                continue
            if exclusions and any(
                keyword in " ".join((title, company, location, description)).lower()
                for keyword in exclusions
            ):
                continue
            if shift and shift not in shift_hint.lower():
                shift_blob = " ".join((title, location, description)).lower()
                if shift not in shift_blob:
                    continue
            visible.append(job)

        try:
            visible.sort(
                key=lambda job: self._sort_value(job, self.sort_column),
                reverse=self.sort_reverse,
            )
        except Exception:
            pass
        self.filtered_jobs = visible
        self.iid_to_job = {}
        for item in self.tree.get_children(""):
            self.tree.delete(item)
        for index, job in enumerate(visible):
            raw_id = job.get("id")
            iid = str(raw_id) if raw_id not in (None, "") else f"job-{index}"
            if iid in self.iid_to_job:
                iid = f"{iid}-{index}"
            self.iid_to_job[iid] = job
            try:
                score = int(job.get("match_score", 0) or 0)
            except (TypeError, ValueError):
                score = 0
            self.tree.insert(
                "", "end", iid=iid,
                values=(
                    score, str(job.get("title", "") or ""),
                    str(job.get("company", "") or ""),
                    str(job.get("source", "") or ""),
                    str(job.get("status", "new") or "new"),
                ),
            )
        if selected_key:
            for iid, job in self.iid_to_job.items():
                if str(job.get("dedupe_key", "") or "") == selected_key:
                    self.tree.selection_set(iid)
                    self.tree.focus(iid)
                    break
        self.status_var.set(f"{len(visible)} of {self._job_total} jobs")
        try:
            self.counter_var.set(f"{self._job_total} jobs")
        except tk.TclError:
            pass
        self._update_empty_state()

    def _sort_value(self, job, column):
        if column == "score":
            try:
                return int(job.get("match_score", 0) or 0)
            except (TypeError, ValueError):
                return 0
        return str(job.get(column, "") or "").lower()

    def _sort_by(self, column):
        if column in self._sort_directions:
            self.sort_reverse = not self._sort_directions[column]
        else:
            self.sort_reverse = column == "score"
        self._sort_directions[column] = self.sort_reverse
        self.sort_column = column
        self._update_sort_headings()
        self._refresh_tree()

    def _update_sort_headings(self):
        labels = {
            "score": "Score", "title": "Title", "company": "Company",
            "source": "Source", "status": "Status",
        }
        for column, label in labels.items():
            indicator = ""
            if column == self.sort_column:
                indicator = " ↓" if self.sort_reverse else " ↑"
            self.tree.heading(
                column, text=label + indicator,
                command=lambda value=column: self._sort_by(value),
            )

    # ------------------------------------------------------------------ preview
    def _on_select(self, _event=None):
        job = self._selected_job()
        if not job:
            self._clear_preview()
            return
        title = str(job.get("title", "") or "Untitled job")
        company = str(job.get("company", "") or "Unknown company")
        source = str(job.get("source", "") or "—")
        try:
            score = int(job.get("match_score", 0) or 0)
        except (TypeError, ValueError):
            score = 0
        self.preview_title_var.set(title)
        self.preview_company_var.set(company)
        self.preview_score_label.configure(text=f"Score {score}")
        self.preview_source_label.configure(text=f"Source: {source}")
        self._set_description(str(job.get("description", "") or "No description available."))
        self._set_message(f"{title} — {company}", MUTED)

    def _clear_preview(self):
        self.preview_title_var.set("Select a job")
        self.preview_company_var.set("Pick a job on the left to preview details.")
        self.preview_score_label.configure(text="Score —")
        self.preview_source_label.configure(text="Source —")
        self._set_description("")

    def _set_description(self, value):
        self.description_text.configure(state="normal")
        self.description_text.delete("1.0", "end")
        self.description_text.insert("1.0", str(value or ""))
        self.description_text.configure(state="disabled")

    # --------------------------------------------------------------------- scan
    def _on_scan(self):
        if self._scan_running:
            return
        if not self.profile:
            self._set_message("Select or create a profile before scanning.", WARNING)
            return
        profile = dict(self.profile)
        profile_id = profile.get("id")
        if profile_id is None:
            self._set_message("Select or create a profile before scanning.", WARNING)
            return
        profile["remote_only"] = bool(self.remote_var.get())
        shift_choice = str(self.shift_var.get() or "Any").strip().lower()
        profile["shift_filter"] = "" if shift_choice in ("any", "") else shift_choice
        extra_excludes = [
            item.strip() for item in str(self.exclude_var.get() or "").split(",")
            if item.strip()
        ]
        profile["exclude_keywords"] = list(profile.get("exclude_keywords", []) or []) + extra_excludes
        self._scan_running = True
        self.scan_button.configure(state="disabled")
        try:
            self.progress.set(0)
            self.progress.pack(side="right")
        except tk.TclError:
            pass
        self.status_var.set("Starting scan…")
        self._set_message("Scanning supported job sources…", MUTED)
        scan_queue = queue.Queue()
        self._scan_queue = scan_queue
        thread = threading.Thread(
            target=self._scan_worker, args=(profile, profile_id, scan_queue),
            daemon=True, name="JobScoutScan",
        )
        thread.start()
        self._poll_queue()

    def _scan_worker(self, profile, profile_id, scan_queue):
        summary = {"found": 0, "inserted": 0, "errors": []}

        def log(message):
            scan_queue.put(("log", str(message or "")))

        try:
            jobs = scrape_all(log=log)
            jobs = list(jobs or [])
            total = len(jobs)
            summary["found"] = total
            scan_queue.put(("progress", 0, max(1, total)))
            for index, job_value in enumerate(jobs, 1):
                try:
                    job = dict(job_value or {})
                    score = int(matcher.score_job(job, profile))
                    job["match_score"] = score
                    job["profile_id"] = profile_id
                    inserted = db.insert_job(job, profile_id=profile_id)
                    key = str(job.get("dedupe_key", "") or "")
                    if key:
                        db.upsert_job_score(key, score, profile_id=profile_id)
                    if inserted:
                        summary["inserted"] += 1
                except Exception as exc:
                    detail = f"Job save failed: {exc}"
                    summary["errors"].append(detail)
                    log(detail)
                scan_queue.put(("progress", index, max(1, total)))
        except BaseException:
            summary["errors"].append(traceback.format_exc())
        finally:
            scan_queue.put(("done", summary))

    def _poll_queue(self):
        if self._polling:
            return
        self._polling = True
        completed = False
        try:
            while True:
                try:
                    message = self._scan_queue.get_nowait()
                except queue.Empty:
                    break
                kind = message[0]
                if kind == "log":
                    self.status_var.set(str(message[1] or "Scanning…")[:120])
                elif kind == "progress":
                    done, total = message[1], max(1, message[2])
                    try:
                        self.progress.set(max(0.0, min(1.0, done / total)))
                    except tk.TclError:
                        pass
                    self.status_var.set(f"Scanning {done}/{total}")
                elif kind == "done":
                    completed = True
                    summary = message[1] or {}
                    self._scan_running = False
                    self.scan_button.configure(state="normal")
                    try:
                        self.progress.pack_forget()
                    except tk.TclError:
                        pass
                    self._load_jobs()
                    errors = summary.get("errors", [])
                    if errors:
                        self._error("Some scan items could not be saved", "\n".join(errors))
                    found = int(summary.get("found", 0) or 0)
                    inserted = int(summary.get("inserted", 0) or 0)
                    self._set_message(
                        f"Scan complete: {inserted} new, {found} found.",
                        SUCCESS if not errors else WARNING,
                    )
                    self.status_var.set("Ready")
        except Exception:
            completed = True
            self._scan_running = False
            self.scan_button.configure(state="normal")
            try:
                self.progress.pack_forget()
            except tk.TclError:
                pass
            self._error("Could not update scan status")
        finally:
            self._polling = False
        if self._scan_running and not completed:
            self.root.after(100, self._poll_queue)

    # ------------------------------------------------------------------ actions
    def _copy_for_ai(self):
        job = self._selected_job()
        if not job:
            self._set_message("Select a job first.", WARNING)
            return
        try:
            profile = self.profile or {}
            pack = matcher.format_ai_prompt_pack(job, profile)
            self.root.clipboard_clear()
            self.root.clipboard_append(str(pack or ""))
            self.root.update()
            self._set_message("Copied!", SUCCESS)
            self.root.after(1500, self._reset_copy_message)
        except Exception:
            self._error("Could not copy the AI prompt pack")

    def _reset_copy_message(self):
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        self._set_message("Select a job to preview details.", MUTED)

    def _open_link(self):
        job = self._selected_job()
        if not job:
            self._set_message("Select a job first.", WARNING)
            return
        url = str(job.get("url", "") or "").strip()
        if not url:
            self._set_message("This job does not have a link.", WARNING)
            return
        try:
            opened = webbrowser.open(url, new=2)
            if not opened:
                self._set_message("Could not open the job link.", WARNING)
            else:
                self._set_message("Opened job link.", SUCCESS)
        except Exception:
            self._error("Could not open the job link")

    def _set_status(self, status):
        job = self._selected_job()
        if not job:
            self._set_message("Select a job first.", WARNING)
            return
        try:
            profile_id = job.get("profile_id")
            if profile_id is None:
                profile_id = self._active_profile_id()
            updated = db.set_job_status(
                job.get("id"), str(status), profile_id=profile_id
            )
            if updated:
                job["status"] = str(status)
                self._refresh_tree()
                self._set_message(f"Marked as {status}.", SUCCESS)
            else:
                self._set_message("Job is no longer in the database.", WARNING)
        except Exception:
            self._error("Could not update job status")

    def _selected_job(self):
        selection = self.tree.selection()
        if not selection:
            return None
        return self.iid_to_job.get(selection[0])

    def _on_local_filter_change(self, *_args):
        if not self._profile_load_guard:
            self._refresh_tree()

    def _set_message(self, message, color=MUTED):
        self.message_var.set(str(message or ""))
        try:
            self.message_label.configure(text_color=color)
        except tk.TclError:
            pass

    def _log_path(self):
        try:
            return str(paths.get_error_log_path())
        except Exception:
            project_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            return os.path.join(project_dir, "data", "jobscout_errors.log")

    def _error(self, message, details=None):
        short_message = str(message or "An error occurred")
        if details is None:
            details = traceback.format_exc()
        details = str(details or "")
        if not details or details.strip() == "NoneType: None":
            details = short_message
        timestamp = datetime.now().isoformat(timespec="seconds")
        try:
            log_path = self._log_path()
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as log_file:
                log_file.write(f"[{timestamp}] {short_message}\n{details}\n\n")
        except Exception:
            pass
        try:
            self._set_message(short_message, DANGER)
            self.status_var.set("Error — see jobscout_errors.log")
        except Exception:
            pass

    def _on_close(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def launch():
    root = ctk.CTk()
    JobScoutApp(root)
    root.mainloop()


if __name__ == "__main__":
    launch()
