"""Main JobScout window: matte dark customtkinter layout, filters, sortable tree, threaded scan."""

import os
import queue
import threading
import traceback
import webbrowser
from urllib.parse import quote_plus
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

from jobscout import db, matcher, paths
from jobscout.scraper import scrape_all
from jobscout.text_clean import (
    append_php_conversion,
    clean_job_description,
    extract_salary_text,
    get_php_rates,
)
from jobscout.ui import theme
from jobscout.ui.ai_modal import AiFilterModalController
from jobscout.ui.settings_modal import SettingsModal
from jobscout.ui.theme import (
    ACCENT, ACCENT_HOVER, BG, BORDER, DANGER, FONT, INPUT, MUTED,
    PANEL, SUCCESS, TEXT, WARNING,
)

SHIFT_CHOICES = ("Any", "day", "night", "flexible")
LEVEL_CHOICES = ("Entry / Junior", "Mid", "Senior", "Any")
MIN_SCORE_CHOICES = ("All", "40+", "60+", "75+")
LEVEL_BY_LABEL = {
    label: level for level, label in matcher.EXPERIENCE_LABELS.items()
}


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
        self._scan_cancel = threading.Event()
        self._polling = False
        self._profile_load_guard = False
        self._view_experience_level = "entry"
        self.inbox_tab_key = "new"
        self._updating_tabs = False
        self._inbox_labels = {}
        self._inbox_key_labels = {}
        self._ai_controller = AiFilterModalController(self)
        self._settings_controller = SettingsModal(self)

        theme.configure_style(self.root)
        self._build_top_bar()
        self._build_filters()
        self._build_workspace()
        self._build_footer()
        self._attach_tooltips()
        self._bind_shortcuts()
        self._load_profiles()
        self._load_jobs()
        self._update_sort_headings()
        self._warm_fx_rates()

    def _warm_fx_rates(self):
        def _worker():
            rates = get_php_rates()
            if rates:
                try:
                    self.root.after(0, self._refresh_tree)
                except tk.TclError:
                    pass
        threading.Thread(target=_worker, daemon=True, name="JobScoutFX").start()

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

        self.profile_var = tk.StringVar(value="No profiles")
        self.profile_combo = ctk.CTkOptionMenu(
            row, values=["No profiles"], variable=self.profile_var,
            width=200, height=34, dynamic_resizing=False, anchor="w",
            fg_color=INPUT, button_color=INPUT, button_hover_color=BORDER,
            text_color=TEXT, dropdown_fg_color=PANEL,
            dropdown_hover_color=BORDER, dropdown_text_color=TEXT,
            font=FONT, command=lambda _value: self._on_profile_change(),
        )
        self.profile_combo.pack(side="left", padx=(0, 6))

        self.edit_profile_button = ctk.CTkButton(
            row, text="Edit", width=64, height=34,
            fg_color=INPUT, hover_color=BORDER, text_color=TEXT,
            command=self._edit_selected_profile, font=FONT,
        )
        self.edit_profile_button.pack(side="left", padx=(0, 6))

        self.ai_filter_button = ctk.CTkButton(
            row, text="+ Profile", width=92, height=34,
            fg_color=INPUT, hover_color=BORDER, text_color=TEXT,
            command=self._open_ai_filter_modal, font=FONT,
        )
        self.ai_filter_button.pack(side="left", padx=(0, 6))

        self.settings_button = ctk.CTkButton(
            row, text="Settings", width=84, height=34,
            fg_color=INPUT, hover_color=BORDER, text_color=TEXT,
            command=self._open_settings, font=FONT,
        )
        self.settings_button.pack(side="left", padx=(0, 6))

        self.delete_profile_button = ctk.CTkButton(
            row, text="Delete", width=72, height=34,
            fg_color="transparent", hover_color=INPUT, text_color=DANGER,
            border_width=0, font=FONT,
            command=self._delete_selected_profile,
        )
        self.delete_profile_button.pack(side="left", padx=(0, 6))

        self.reset_jobs_button = ctk.CTkButton(
            row, text="Reset Jobs", width=92, height=34,
            fg_color="transparent", hover_color=INPUT, text_color=WARNING,
            border_width=1, border_color=WARNING, font=FONT,
            command=self._reset_profile_jobs,
        )
        self.reset_jobs_button.pack(side="left", padx=(0, 8))

        self.counter_var = tk.StringVar(value="0 jobs")
        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ctk.CTkLabel(
            row, textvariable=self.status_var, font=FONT,
            text_color=MUTED, anchor="w",
        )
        self.status_label.pack(side="left", padx=(4, 10))

        self.scan_button = ctk.CTkButton(
            row, text="Scan Jobs", width=116, height=34,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff",
            font=theme.HEADING_FONT, command=self._on_scan,
        )
        self.scan_button.pack(side="right")

        self.cancel_button = ctk.CTkButton(
            row, text="Cancel", width=80, height=34,
            fg_color=INPUT, hover_color=BORDER, text_color=WARNING,
            font=FONT, command=self._cancel_scan,
        )

        self.progress = ctk.CTkProgressBar(
            row, height=8, mode="determinate", width=130,
            fg_color=INPUT, progress_color=ACCENT,
        )
        self.progress.set(0)
        self.progress.pack(side="right", padx=(0, 10))
        self.progress.pack_forget()

    def _open_ai_filter_modal(self):
        self._ai_controller.open()

    def _edit_selected_profile(self):
        name = str(self.profile_var.get() or "").strip()
        if not name or name not in self.profile_rows:
            self._set_message("Select a profile to edit.", WARNING)
            return
        self._ai_controller.open(name)

    def _open_settings(self):
        self._settings_controller.open()

    # ----------------------------------------------------------------- filters
    def _build_filters(self):
        frame = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        frame.pack(fill="x", padx=12, pady=(0, 6))
        self.filters_frame = frame

        row = ctk.CTkFrame(frame, fg_color="transparent")
        row.pack(fill="x")
        row.grid_columnconfigure(11, weight=1)

        self.remote_var = tk.BooleanVar(value=True)
        self.remote_switch = ctk.CTkSwitch(
            row, text="Remote-only", variable=self.remote_var,
            onvalue=True, offvalue=False, font=FONT, text_color=TEXT,
            progress_color=ACCENT, button_color=TEXT,
            command=self._refresh_tree,
        )
        self.remote_switch.grid(row=0, column=0, sticky="w", padx=(2, 10), pady=4)

        self.ph_only_var = tk.BooleanVar(value=True)
        self.ph_only_switch = ctk.CTkSwitch(
            row, text="PH / Worldwide only", variable=self.ph_only_var,
            onvalue=True, offvalue=False, font=FONT, text_color=TEXT,
            progress_color=ACCENT, button_color=TEXT,
            command=self._refresh_tree,
        )
        self.ph_only_switch.grid(row=0, column=1, sticky="w", padx=(0, 12), pady=4)

        def add_label(text, column):
            ctk.CTkLabel(
                row, text=text, font=FONT, text_color=MUTED
            ).grid(row=0, column=column, sticky="w", padx=(0, 5))

        def add_menu(values, variable, column, width=106, command=None):
            widget = ctk.CTkOptionMenu(
                row, values=list(values), variable=variable,
                width=width, height=32, fg_color=INPUT, button_color=INPUT,
                button_hover_color=BORDER, text_color=TEXT,
                dropdown_fg_color=PANEL, dropdown_hover_color=BORDER,
                dropdown_text_color=TEXT, font=FONT, command=command,
            )
            widget.grid(row=0, column=column, sticky="w", padx=(0, 10))
            return widget

        add_label("Level", 2)
        self.level_var = tk.StringVar(value="Entry / Junior")
        self.level_menu = add_menu(
            LEVEL_CHOICES, self.level_var, 3, width=126,
            command=self._on_level_change,
        )

        add_label("Shift", 4)
        self.shift_var = tk.StringVar(value="Any")
        self.shift_menu = add_menu(SHIFT_CHOICES, self.shift_var, 5, width=92)
        self.shift_var.trace_add("write", self._on_local_filter_change)

        add_label("Min Score", 6)
        self.min_score_var = tk.StringVar(value="All")
        self.min_score_menu = add_menu(
            MIN_SCORE_CHOICES, self.min_score_var, 7, width=78,
            command=lambda _value: self._refresh_tree(),
        )

        add_label("Exclude", 8)
        self.exclude_var = tk.StringVar()
        self.exclude_entry = ctk.CTkEntry(
            row, textvariable=self.exclude_var, height=32, width=140,
            fg_color=INPUT, border_color=BORDER, text_color=TEXT,
            placeholder_text="comma-separated", font=FONT,
        )
        self.exclude_entry.grid(row=0, column=9, sticky="w", padx=(0, 10))
        self.exclude_var.trace_add("write", self._on_local_filter_change)

        add_label("Search", 10)
        self.search_var = tk.StringVar()
        self.search_entry = ctk.CTkEntry(
            row, textvariable=self.search_var, height=32,
            fg_color=INPUT, border_color=BORDER, text_color=TEXT,
            placeholder_text="title, company, keyword…", font=FONT,
        )
        self.search_entry.grid(row=0, column=11, sticky="ew")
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
        left.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(7, weight=1)

        self.inbox_tabs = ctk.CTkSegmentedButton(
            left, values=["Inbox (0)", "Saved (0)", "Applied (0)", "Hidden (0)", "All (0)"],
            command=self._on_inbox_tab, font=theme.HEADING_FONT, height=34,
            fg_color=INPUT, selected_color=ACCENT, selected_hover_color=ACCENT_HOVER,
            unselected_color=INPUT, unselected_hover_color=BORDER, text_color=TEXT,
        )
        self.inbox_tabs.grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(8, 0)
        )

        self.tab_empty_var = tk.StringVar(value="")
        self.tab_empty_label = ctk.CTkLabel(
            left, textvariable=self.tab_empty_var, font=FONT,
            text_color=MUTED, justify="center", wraplength=340,
        )

        columns = ("score", "title", "company", "salary", "source", "status")
        self.tree = ttk.Treeview(
            left, columns=columns, show="headings", selectmode="browse",
        )
        self.tree.heading("score", text="Score", command=lambda: self._sort_by("score"))
        self.tree.heading("title", text="Title", command=lambda: self._sort_by("title"))
        self.tree.heading("company", text="Company", command=lambda: self._sort_by("company"))
        self.tree.heading("salary", text="Salary", command=lambda: self._sort_by("salary"))
        self.tree.heading("source", text="Source", command=lambda: self._sort_by("source"))
        self.tree.heading("status", text="Status", command=lambda: self._sort_by("status"))
        self.tree.column("score", width=58, minwidth=50, stretch=False, anchor="center")
        self.tree.column("title", width=250, minwidth=140, stretch=True, anchor="w")
        self.tree.column("company", width=150, minwidth=95, stretch=True, anchor="w")
        self.tree.column("salary", width=108, minwidth=80, stretch=False, anchor="center")
        self.tree.column("source", width=90, minwidth=68, stretch=False, anchor="w")
        self.tree.column("status", width=78, minwidth=64, stretch=False, anchor="center")
        self.tree.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=8)
        self.tree_scroll = ctk.CTkScrollbar(
            left, orientation="vertical", command=self.tree.yview,
            width=12, fg_color=PANEL, button_color=INPUT, button_hover_color=BORDER,
        )
        self.tree_scroll.grid(row=1, column=1, sticky="ns", padx=(2, 6), pady=8)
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
        self.preview_company_label.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 4))

        self.preview_meta_var = tk.StringVar(value="Location · Shift · Source")
        self.preview_meta_label = ctk.CTkLabel(
            right, textvariable=self.preview_meta_var, font=FONT,
            text_color=MUTED, anchor="w", justify="left", wraplength=420,
        )
        self.preview_meta_label.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 6))

        badge_row = ctk.CTkFrame(right, fg_color="transparent")
        badge_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 6))
        self.preview_score_label = ctk.CTkLabel(
            badge_row, text="Score —", font=theme.HEADING_FONT,
            text_color=TEXT, fg_color=theme.SELECTION, corner_radius=8, padx=10, pady=3,
        )
        self.preview_score_label.pack(side="left", padx=(0, 8))
        self.preview_source_label = ctk.CTkLabel(
            badge_row, text="Source —", font=FONT,
            text_color=MUTED, fg_color=INPUT, corner_radius=8, padx=10, pady=3,
        )
        self.preview_source_label.pack(side="left", padx=(0, 8))
        self.preview_status_label = ctk.CTkLabel(
            badge_row, text="Inbox", font=theme.HEADING_FONT,
            text_color=TEXT, fg_color=INPUT, corner_radius=8, padx=10, pady=3,
        )
        self.preview_status_label.pack(side="left", padx=(0, 8))
        self.preview_salary_label = ctk.CTkLabel(
            badge_row, text="Salary not listed", font=FONT,
            text_color=MUTED, fg_color=INPUT, corner_radius=8, padx=10, pady=3,
        )
        self.preview_salary_label.pack(side="left")

        self.preview_keywords_var = tk.StringVar(value="")
        self.preview_keywords_label = ctk.CTkLabel(
            right, textvariable=self.preview_keywords_var, font=FONT,
            text_color=SUCCESS, anchor="w", justify="left", wraplength=420,
        )
        self.preview_keywords_label.grid(
            row=4, column=0, sticky="ew", padx=16, pady=(0, 2)
        )

        self.preview_warnings_var = tk.StringVar(value="")
        self.preview_warnings_label = ctk.CTkLabel(
            right, textvariable=self.preview_warnings_var, font=FONT,
            text_color=WARNING, anchor="w", justify="left", wraplength=420,
        )
        self.preview_warnings_label.grid(
            row=5, column=0, sticky="ew", padx=16, pady=(0, 6)
        )

        card_actions = ctk.CTkFrame(right, fg_color="transparent")
        card_actions.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.open_apply_button = ctk.CTkButton(
            card_actions, text="Open & Apply", width=132, height=34,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="#ffffff",
            font=theme.HEADING_FONT, command=self._open_link,
        )
        self.open_apply_button.pack(side="left", padx=(0, 8))
        self.copy_job_button = ctk.CTkButton(
            card_actions, text="Copy This Job", width=132, height=34,
            fg_color=INPUT, hover_color=BORDER, text_color=TEXT,
            font=FONT, command=self._copy_this_job,
        )
        self.copy_job_button.pack(side="left", padx=(0, 8))
        self.find_direct_button = ctk.CTkButton(
            card_actions, text="Find Direct", width=108, height=34,
            fg_color=INPUT, hover_color=BORDER, text_color=MUTED,
            font=FONT, command=self._find_direct_posting,
        )
        self.find_direct_button.pack(side="left")

        self.description_text = ctk.CTkTextbox(
            right, wrap="word", font=("Segoe UI", 13), fg_color=INPUT,
            text_color=TEXT, border_width=0, corner_radius=8,
            scrollbar_button_color=INPUT, scrollbar_button_hover_color=BORDER,
        )
        self.description_text.grid(row=7, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self.description_text.configure(state="disabled")
        try:
            self.description_text._textbox.configure(
                spacing1=2, spacing2=4, spacing3=8, padx=10, pady=8,
            )
        except (tk.TclError, AttributeError):
            pass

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

        self.copy_button = make_button(
            buttons, "Copy Top Jobs for AI", self._copy_top_jobs_for_ai, width=172,
        )
        self.copy_button.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(buttons, text="│", text_color=BORDER).pack(side="left", padx=(0, 10))

        self.status_buttons = {}
        for label, status, color, width in (
            ("Reset to Inbox", "new", TEXT, 118),
            ("Save", "saved", ACCENT, 76),
            ("Apply", "applied", SUCCESS, 76),
            ("Hide", "hidden", MUTED, 76),
        ):
            button = make_button(
                buttons, label, lambda value=status: self._set_status(value),
                width=width, color=color,
            )
            button.pack(side="left", padx=(0, 6))
            self.status_buttons[status] = button

    def _attach_tooltips(self):
        # Top bar
        theme.attach_tooltip(self.edit_profile_button, "Edit the selected profile's keywords and filters.")
        theme.attach_tooltip(self.ai_filter_button, "Create a new profile from a resume, AI, or manual settings.")
        theme.attach_tooltip(self.settings_button, "Open JobScout settings (optional API key).")
        theme.attach_tooltip(self.scan_button, "Fetch fresh listings and score them against this profile.")
        theme.attach_tooltip(self.delete_profile_button, "Delete the selected profile and its saved jobs.")
        theme.attach_tooltip(
            self.reset_jobs_button,
            "Clear all jobs for this profile so you can re-scan fresh. Keeps profile settings and API keys.",
        )
        # Filter bar
        theme.attach_tooltip(self.remote_switch, "Show only jobs that mention remote work.")
        theme.attach_tooltip(
            self.ph_only_switch,
            "Hide jobs explicitly restricted to US, Canada, UK, EU, LatAm, or other regions outside PH/Worldwide.",
        )
        theme.attach_tooltip(self.level_menu, "Filter out roles above your target experience level.")
        theme.attach_tooltip(self.shift_menu, "Filter by day, night, or flexible shift preference.")
        theme.attach_tooltip(self.min_score_menu, "Hide jobs below the selected match score.")
        theme.attach_tooltip(self.exclude_entry, "Comma-separated keywords to exclude from results.")
        theme.attach_tooltip(self.search_entry, "Search title, company, source, or description (Ctrl+F).")
        # Preview & Footer
        theme.attach_tooltip(self.open_apply_button, "Open this job listing in your browser (O).")
        theme.attach_tooltip(
            self.find_direct_button,
            "Link broken or paywalled? Searches Google for the company's real career page.",
        )
        theme.attach_tooltip(self.copy_job_button, "Copy a prompt pack for this job to paste into any AI (C).")
        theme.attach_tooltip(self.copy_button, "Copy the top visible jobs as one prompt pack for any AI.")
        theme.attach_tooltip(self.status_buttons["saved"], "Move this job to Saved (S).")
        theme.attach_tooltip(self.status_buttons["applied"], "Mark this job as Applied (A).")
        theme.attach_tooltip(self.status_buttons["hidden"], "Move this job to Hidden (H).")
        theme.attach_tooltip(self.status_buttons["new"], "Move this job back to Inbox.")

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
            self.edit_profile_button.configure(
                state="normal" if self.profile_rows else "disabled"
            )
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
            level = str(self.profile.get("experience_level") or "entry").lower()
            if level not in matcher.EXPERIENCE_LEVELS:
                level = "entry"
            self._view_experience_level = level
            self.level_var.set(
                matcher.EXPERIENCE_LABELS.get(level, "Entry / Junior")
            )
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

    def _reset_profile_jobs(self):
        if not self.profile or self.profile.get("id") is None:
            self._set_message("Select a profile first.", WARNING)
            return
        profile_name = str(self.profile.get("name", "") or "this profile")
        profile_id = int(self.profile["id"])
        confirmed = messagebox.askyesno(
            "Reset Jobs",
            f"Clear all jobs for '{profile_name}'?\n\n"
            "This removes Inbox, Saved, Applied, and Hidden jobs for this profile only. "
            "Your profile settings, keywords, other profiles, and API keys will NOT be deleted.",
            parent=self.root,
        )
        if not confirmed:
            return
        try:
            count = db.clear_profile_jobs(profile_id)
            self.jobs = []
            self.filtered_jobs = []
            self._job_total = 0
            self._clear_preview()
            self._refresh_tree()
            self._set_message(f"Cleared {count} jobs for '{profile_name}'.", SUCCESS)
        except Exception:
            self._error("Could not clear jobs for this profile")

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
        ph_only = bool(self.ph_only_var.get()) if hasattr(self, "ph_only_var") else True
        status_filter = str(getattr(self, "inbox_tab_key", "new") or "new")
        level = str(getattr(self, "_view_experience_level", "entry") or "entry")
        if level == "entry":
            level_terms = matcher.ENTRY_SENIORITY_TITLE_TERMS
        elif level == "mid":
            level_terms = matcher.SENIORITY_TITLE_TERMS
        else:
            level_terms = ()
        min_score_text = (
            str(self.min_score_var.get()) if hasattr(self, "min_score_var") else "All"
        )
        try:
            min_score = (
                int(min_score_text.rstrip("+")) if min_score_text.endswith("+") else 0
            )
        except (TypeError, ValueError):
            min_score = 0
        visible = []
        for job in self.jobs:
            title = str(job.get("title", "") or "")
            company = str(job.get("company", "") or "")
            source = str(job.get("source", "") or "")
            status = str(job.get("status", "new") or "new")
            location = str(job.get("location", "") or "")
            description = str(job.get("description", "") or "")
            shift_hint = str(job.get("shift_hint", "") or "")
            if status_filter != "all" and status != status_filter:
                continue
            if level_terms and matcher.title_has_seniority(title, level_terms):
                continue
            try:
                job_score = int(job.get("match_score", 0) or 0)
            except (TypeError, ValueError):
                job_score = 0
            if job_score < min_score:
                continue
            search_blob = " ".join((title, company, source, location, description, status)).lower()
            if search and search not in search_blob:
                continue
            if remote_only and "remote" not in " ".join((title, location, description)).lower():
                continue
            if ph_only:
                eligible, _reason = matcher.is_ph_eligible(location, description)
                if not eligible:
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

        deduped_visible = {}
        visible_order = []
        for job in visible:
            key = (
                str(job.get("company", "") or "").strip().lower(),
                str(job.get("title", "") or "").strip().lower(),
            )
            is_google = "google.com/search" in str(job.get("url", "") or "").lower()
            if key not in deduped_visible:
                deduped_visible[key] = (job, is_google)
                visible_order.append(key)
            else:
                prev_job, prev_is_google = deduped_visible[key]
                if prev_is_google and not is_google:
                    deduped_visible[key] = (job, is_google)
        visible = [deduped_visible[k][0] for k in visible_order]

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
            salary_raw = (
                str(job.get("salary", "") or "").strip()
                or extract_salary_text(job.get("description", "") or "")
            )
            salary_display = append_php_conversion(salary_raw) if salary_raw else "—"
            self.tree.insert(
                "", "end", iid=iid,
                values=(
                    score, str(job.get("title", "") or ""),
                    str(job.get("company", "") or ""),
                    salary_display,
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
        self._update_inbox_tabs()
        self._update_tab_empty_message(visible, status_filter)
        self._update_empty_state()

    def _update_tab_empty_message(self, visible, status_filter):
        label = getattr(self, "tab_empty_label", None)
        if label is None:
            return
        if visible or not self.profile_rows or len(self.jobs) == 0:
            try:
                label.place_forget()
            except tk.TclError:
                pass
            return
        messages = {
            "new": "No new jobs in Inbox matching these filters.",
            "saved": "No saved jobs yet. Select a job in Inbox and click Save.",
            "applied": "No applied jobs yet. Select a job and click Apply.",
            "hidden": "No hidden jobs yet. Select a job and click Hide.",
            "all": "No jobs match the current filters.",
        }
        try:
            self.tab_empty_var.set(messages.get(status_filter, "No jobs match these filters."))
            label.place(in_=self.tree, relx=0.5, rely=0.45, anchor="center")
            label.lift()
        except tk.TclError:
            pass

    def _status_counts(self):
        counts = {
            "new": 0, "saved": 0, "applied": 0, "hidden": 0,
            "all": len(self.jobs),
        }
        for job in self.jobs:
            status = str(job.get("status", "new") or "new")
            if status in counts:
                counts[status] += 1
        return counts

    def _update_inbox_tabs(self):
        tabs = getattr(self, "inbox_tabs", None)
        if tabs is None:
            return
        counts = self._status_counts()
        labels = []
        label_to_key = {}
        key_to_label = {}
        for key, prefix in (
            ("new", "Inbox"),
            ("saved", "Saved"),
            ("applied", "Applied"),
            ("hidden", "Hidden"),
            ("all", "All"),
        ):
            text = f"{prefix} ({counts.get(key, 0)})"
            labels.append(text)
            label_to_key[text] = key
            key_to_label[key] = text
        self._inbox_labels = label_to_key
        self._inbox_key_labels = key_to_label
        current = key_to_label.get(self.inbox_tab_key, labels[0])
        self._updating_tabs = True
        try:
            tabs.configure(values=labels)
            tabs.set(current)
        except tk.TclError:
            pass
        finally:
            self._updating_tabs = False

    def _on_inbox_tab(self, value):
        if self._updating_tabs:
            return
        self.inbox_tab_key = self._inbox_labels.get(str(value), "new")
        self._refresh_tree()
        self._select_first_visible()

    def _select_first_visible(self):
        children = self.tree.get_children("")
        if not children:
            self._clear_preview()
            return
        self.tree.selection_set(children[0])
        self.tree.focus(children[0])
        self._on_select()

    def _select_index(self, index):
        children = self.tree.get_children("")
        if not children:
            self._clear_preview()
            return
        target = children[max(0, min(int(index), len(children) - 1))]
        self.tree.selection_set(target)
        self.tree.focus(target)
        self._on_select()

    def _on_level_change(self, value=None):
        if self._profile_load_guard:
            return
        label = str(value or self.level_var.get() or "Entry / Junior")
        level = LEVEL_BY_LABEL.get(label, "entry")
        self._view_experience_level = level
        if self.profile:
            self.profile["experience_level"] = level
        self._load_jobs()

    def _sort_value(self, job, column):
        if column == "score":
            try:
                return int(job.get("match_score", 0) or 0)
            except (TypeError, ValueError):
                return 0
        if column == "salary":
            import re as _re
            raw = str(job.get("salary", "") or "").strip()
            if not raw:
                raw = extract_salary_text(job.get("description", "") or "")
            m = _re.search(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kK])?", raw)
            if not m:
                return float("-inf") if self.sort_reverse else float("inf")
            val = float(m.group(1).replace(",", "")) * (1000.0 if m.group(2) else 1.0)
            low = raw.lower()
            if "/hr" in low:
                val *= 160.0
            elif "/yr" in low:
                val /= 12.0
            return val
        return str(job.get(column, "") or "").lower()

    def _sort_by(self, column):
        if column in self._sort_directions:
            self.sort_reverse = not self._sort_directions[column]
        else:
            self.sort_reverse = column in ("score", "salary")
        self._sort_directions[column] = self.sort_reverse
        self.sort_column = column
        self._update_sort_headings()
        self._refresh_tree()

    def _update_sort_headings(self):
        labels = {
            "score": "Score", "title": "Title", "company": "Company",
            "salary": "Salary", "source": "Source", "status": "Status",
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
        location = str(job.get("location", "") or "").strip() or "Location not listed"
        shift = str(job.get("shift_hint", "") or "").strip() or "Shift not specified"
        try:
            score = int(job.get("match_score", 0) or 0)
        except (TypeError, ValueError):
            score = 0
        try:
            explanation = matcher.explain_job_score(job, self.profile or {})
        except Exception:
            explanation = {}

        self.preview_title_var.set(title)
        self.preview_company_var.set(company)
        self.preview_meta_var.set(f"{location}  ·  {shift}")
        self.preview_score_label.configure(text=f"Score {score}")
        self.preview_source_label.configure(text=f"Source: {source}")
        raw_status = str(job.get("status", "new") or "new").strip().lower()
        status_meta = {
            "new": ("Inbox", INPUT, TEXT),
            "saved": ("Saved", theme.SELECTION, ACCENT),
            "applied": ("Applied", "#143524", SUCCESS),
            "hidden": ("Hidden", INPUT, MUTED),
        }
        badge_text, badge_bg, badge_fg = status_meta.get(raw_status, ("Inbox", INPUT, TEXT))
        self.preview_status_label.configure(
            text=badge_text, fg_color=badge_bg, text_color=badge_fg
        )
        salary_text = (
            str(job.get("salary", "") or "").strip()
            or extract_salary_text(job.get("description", "") or "")
        )
        if salary_text:
            self.preview_salary_label.configure(
                text=append_php_conversion(salary_text), fg_color="#143524", text_color=SUCCESS,
            )
        else:
            self.preview_salary_label.configure(
                text="Salary not listed", fg_color=INPUT, text_color=MUTED,
            )
        self._highlight_status_button(raw_status)

        matched = [
            str(keyword) for keyword in explanation.get("matched_keywords", [])
            if str(keyword).strip()
        ]
        if matched:
            self.preview_keywords_var.set("Matches: " + ", ".join(matched))
            self.preview_keywords_label.configure(text_color=SUCCESS)
        else:
            self.preview_keywords_var.set("No keyword matches")
            self.preview_keywords_label.configure(text_color=MUTED)

        warnings = [
            str(warning) for warning in explanation.get("warnings", [])
            if str(warning).strip()
        ]
        job_url_low = str(job.get("url", "") or "").lower()
        if "google.com/search" in job_url_low:
            warnings.append("Generic Google Jobs link — try Find Direct")
        elif any(dom in job_url_low for dom in ("jobleads.com", "jobgether.com", "praxy.me")):
            warnings.append("Aggregator link — may redirect or expire; try Find Direct if broken")
        self.preview_warnings_var.set(
            "⚠ " + "  ·  ".join(warnings) if warnings else ""
        )

        self._set_description(str(job.get("description", "") or "No description available."))
        self._set_message(f"{title} — {company}", MUTED)

    def _clear_preview(self):
        self.preview_title_var.set("Select a job")
        self.preview_company_var.set("Pick a job on the left to preview details.")
        self.preview_meta_var.set("Location · Shift · Source")
        self.preview_score_label.configure(text="Score —")
        self.preview_source_label.configure(text="Source —")
        self.preview_status_label.configure(text="Inbox", fg_color=INPUT, text_color=MUTED)
        self.preview_salary_label.configure(text="Salary not listed", fg_color=INPUT, text_color=MUTED)
        self._highlight_status_button(None)
        self.preview_keywords_var.set("")
        self.preview_warnings_var.set("")
        self._set_description("")

    def _highlight_status_button(self, active_status):
        for status, button in getattr(self, "status_buttons", {}).items():
            try:
                if active_status and status == active_status:
                    button.configure(fg_color=theme.SELECTION, border_width=1, border_color=BORDER)
                else:
                    button.configure(fg_color=INPUT, border_width=0)
            except tk.TclError:
                pass

    def _set_description(self, value):
        self.description_text.configure(state="normal")
        self.description_text.delete("1.0", "end")
        self.description_text.insert("1.0", clean_job_description(value))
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
        self._scan_cancel = threading.Event()
        self._scan_running = True
        self.scan_button.configure(state="disabled")
        try:
            self.cancel_button.configure(state="normal")
            self.cancel_button.pack(side="right", padx=(0, 8))
            self.progress.set(0)
            self.progress.pack(side="right")
        except tk.TclError:
            pass
        self.status_var.set("Starting scan…")
        self._set_message("Scanning supported job sources…", MUTED)
        scan_queue = queue.Queue()
        self._scan_queue = scan_queue
        thread = threading.Thread(
            target=self._scan_worker,
            args=(profile, profile_id, scan_queue, self._scan_cancel),
            daemon=True, name="JobScoutScan",
        )
        thread.start()
        self._poll_queue()

    def _cancel_scan(self):
        if not self._scan_running:
            return
        self._scan_cancel.set()
        self.status_var.set("Cancelling…")
        self._set_message("Cancelling scan after the current fetch…", WARNING)
        try:
            self.cancel_button.configure(state="disabled")
        except tk.TclError:
            pass

    def _scan_worker(self, profile, profile_id, scan_queue, cancel_event):
        summary = {"found": 0, "inserted": 0, "errors": [], "cancelled": False}

        def log(message):
            scan_queue.put(("log", str(message or "")))

        try:
            jobs = scrape_all(log=log)
            jobs = list(jobs or [])
            total = len(jobs)
            summary["found"] = total
            scan_queue.put(("progress", 0, max(1, total)))
            if cancel_event.is_set():
                summary["cancelled"] = True
                log("Scan cancelled.")
                return
            for index, job_value in enumerate(jobs, 1):
                if cancel_event.is_set():
                    summary["cancelled"] = True
                    log("Scan cancelled.")
                    break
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
                        self.cancel_button.pack_forget()
                        self.cancel_button.configure(state="normal")
                        self.progress.pack_forget()
                    except tk.TclError:
                        pass
                    self._load_jobs()
                    errors = summary.get("errors", [])
                    if errors:
                        self._error("Some scan items could not be saved", "\n".join(errors))
                    found = int(summary.get("found", 0) or 0)
                    inserted = int(summary.get("inserted", 0) or 0)
                    if summary.get("cancelled"):
                        self._set_message(
                            f"Scan cancelled: {inserted} new, {found} found.", WARNING
                        )
                    else:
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
                self.cancel_button.pack_forget()
                self.progress.pack_forget()
            except tk.TclError:
                pass
            self._error("Could not update scan status")
        finally:
            self._polling = False
        if self._scan_running and not completed:
            self.root.after(100, self._poll_queue)

    # ------------------------------------------------------------------ actions
    def _copy_to_clipboard(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(str(text or ""))
        self.root.update()

    def _copy_this_job(self):
        job = self._selected_job()
        if not job:
            self._set_message("Select a job first.", WARNING)
            return
        try:
            pack = matcher.format_ai_prompt_pack(job, self.profile or {})
            self._copy_to_clipboard(pack)
            self._set_message("Copied this job for AI.", SUCCESS)
            self.root.after(1800, self._reset_copy_message)
        except Exception:
            self._error("Could not copy the AI prompt pack")

    def _copy_top_jobs_for_ai(self):
        jobs = list(self.filtered_jobs)
        if not jobs:
            self._set_message("No visible jobs to copy.", WARNING)
            return
        try:
            col_label = {
                "score": "Score", "title": "Title", "company": "Company",
                "salary": "Salary", "source": "Source", "status": "Status",
            }.get(self.sort_column, str(self.sort_column or "Score").title())
            sort_label = f"{col_label} ({'desc' if self.sort_reverse else 'asc'})"
            pack = matcher.format_top_jobs_ai_pack(
                jobs, self.profile or {}, limit=12,
                preserve_order=True, sort_label=sort_label,
            )
            self._copy_to_clipboard(pack)
            self._set_message(
                f"Copied top {min(12, len(jobs))} jobs for AI.", SUCCESS
            )
            self.root.after(1800, self._reset_copy_message)
        except Exception:
            self._error("Could not copy the batch AI prompt")

    def _reset_copy_message(self):
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        job = self._selected_job()
        if job:
            title = str(job.get("title", "") or "Untitled job")
            company = str(job.get("company", "") or "Unknown company")
            self._set_message(f"{title} — {company}", MUTED)
        else:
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
        if "google.com/search" in url.lower():
            self._find_direct_posting()
            return
        try:
            opened = webbrowser.open(url, new=2)
            if not opened:
                self._set_message("Could not open the job link.", WARNING)
            else:
                self._set_message("Opened job link.", SUCCESS)
        except Exception:
            self._error("Could not open the job link")

    def _find_direct_posting(self):
        job = self._selected_job()
        if not job:
            self._set_message("Select a job first.", WARNING)
            return
        company = str(job.get("company", "") or "").strip()
        title = str(job.get("title", "") or "").strip()
        query = f'"{company}" "{title}" apply'.strip()
        url = f"https://www.google.com/search?q={quote_plus(query)}"
        try:
            webbrowser.open(url, new=2)
            self._set_message("Opened Google search for direct posting.", SUCCESS)
        except Exception:
            self._error("Could not open browser search")

    def _set_status(self, status):
        job = self._selected_job()
        if not job:
            self._set_message("Select a job first.", WARNING)
            return
        selection = self.tree.selection()
        selected_iid = selection[0] if selection else None
        children = list(self.tree.get_children(""))
        index = children.index(selected_iid) if selected_iid in children else 0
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
                remaining = [
                    iid for iid, item in self.iid_to_job.items() if item is job
                ]
                if remaining:
                    self.tree.selection_set(remaining[0])
                    self.tree.focus(remaining[0])
                    self._on_select()
                else:
                    self._select_index(index)
                self._set_message(f"Marked as {status}.", SUCCESS)
            else:
                self._set_message("Job is no longer in the database.", WARNING)
        except Exception:
            self._error("Could not update job status")

    def _bind_shortcuts(self):
        self.root.bind("<KeyPress>", self._on_shortcut)

    def _on_shortcut(self, event):
        key = str(event.keysym or "").lower()
        ctrl = bool(event.state & 0x4)
        if ctrl and key == "f":
            self.search_entry.focus_set()
            return "break"
        if ctrl:
            return None
        widget = self.root.focus_get()
        if isinstance(widget, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox)):
            return None
        actions = {
            "s": lambda: self._set_status("saved"),
            "a": lambda: self._set_status("applied"),
            "h": lambda: self._set_status("hidden"),
            "o": self._open_link,
            "c": self._copy_this_job,
        }
        action = actions.get(key)
        if action is None:
            return None
        action()
        return "break"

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
