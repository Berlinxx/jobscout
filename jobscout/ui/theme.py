"""Matte dark theme, customtkinter setup, ttk styles, DPI awareness and clamping."""

import tkinter as tk
from tkinter import ttk

import customtkinter

customtkinter.set_appearance_mode("dark")
customtkinter.set_default_color_theme("blue")

BG = "#111318"
PANEL = "#191d24"
INPUT = "#222832"
BORDER = "#2d3542"
TEXT = "#eef2f7"
MUTED = "#8f9bb0"
ACCENT = "#3b82f6"
ACCENT_HOVER = "#2563eb"
SUCCESS = "#22c55e"
WARNING = "#f59e0b"
DANGER = "#ef4444"
SELECTION = "#1e3a5f"

FONT = ("Segoe UI", 13)
HEADING_FONT = ("Segoe UI", 13, "bold")
TITLE_FONT = ("Segoe UI", 18, "bold")
MONO_FONT = ("Consolas", 12)
CARD_RADIUS = 10


def enable_dpi_awareness():
    """No-op: customtkinter handles Windows DPI scaling automatically."""
    return None


def clamp_geometry(root):
    try:
        root.update_idletasks()
        scale = root.winfo_fpixels("1i") / 96.0
        screen_width = max(1, root.winfo_screenwidth())
        screen_height = max(1, root.winfo_screenheight())
        desired_width = int(1400 * scale)
        desired_height = int(880 * scale)
        width = max(1, min(desired_width, int(screen_width * 0.92)))
        height = max(1, min(desired_height, int(screen_height * 0.92)))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(
            min(max(1, int(900 * scale)), width),
            min(max(1, int(560 * scale)), height),
        )
    except Exception:
        try:
            screen_width = max(1, root.winfo_screenwidth())
            screen_height = max(1, root.winfo_screenheight())
            width = max(1, int(screen_width * 0.92))
            height = max(1, int(screen_height * 0.92))
            x = max(0, (screen_width - width) // 2)
            y = max(0, (screen_height - height) // 2)
            root.geometry(f"{width}x{height}+{x}+{y}")
            root.minsize(width, height)
        except Exception:
            pass


def clamp_toplevel(window, width, height):
    """Center a dialog over its parent without overflowing the screen."""
    try:
        window.update_idletasks()
        parent = window.master
        screen_width = max(1, window.winfo_screenwidth())
        screen_height = max(1, window.winfo_screenheight())
        width = min(int(width), int(screen_width * 0.94))
        height = min(int(height), int(screen_height * 0.92))
        try:
            parent_x = parent.winfo_rootx()
            parent_y = parent.winfo_rooty()
            parent_w = parent.winfo_width()
            parent_h = parent.winfo_height()
        except tk.TclError:
            parent_x, parent_y, parent_w, parent_h = 0, 0, screen_width, screen_height
        x = int(parent_x + (parent_w - width) / 2)
        y = int(parent_y + (parent_h - height) / 2)
        x = max(0, min(x, screen_width - width))
        y = max(0, min(y, screen_height - height))
        window.geometry(f"{width}x{height}+{x}+{y}")
    except Exception:
        pass


def configure_treeview_style(root):
    """Borderless matte Treeview: no white focus ring, dark headings, roomy rows."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.configure(
        "Treeview",
        background=PANEL,
        fieldbackground=PANEL,
        foreground=TEXT,
        bordercolor=PANEL,
        borderwidth=0,
        relief="flat",
        font=FONT,
        rowheight=36,
    )
    style.map(
        "Treeview",
        background=[("selected", SELECTION)],
        foreground=[("selected", TEXT)],
    )
    style.configure(
        "Treeview.Heading",
        background=INPUT,
        foreground=MUTED,
        bordercolor=PANEL,
        borderwidth=0,
        relief="flat",
        font=HEADING_FONT,
        padding=(8, 8),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", BORDER), ("pressed", BORDER)],
        foreground=[("active", TEXT), ("pressed", TEXT)],
        relief=[("pressed", "flat")],
    )
    style.configure("TSeparator", background=BORDER)


def configure_style(root):
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("TFrame", background=BG)
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("TLabel", background=BG, foreground=TEXT, font=FONT)
    style.configure("Panel.TLabel", background=PANEL, foreground=TEXT, font=FONT)
    style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT)
    style.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED, font=FONT)
    style.configure("Heading.TLabel", background=BG, foreground=TEXT, font=HEADING_FONT)
    style.configure("TButton", background=INPUT, foreground=TEXT,
                    bordercolor=BORDER, padding=(12, 8), font=FONT)
    style.map(
        "TButton",
        background=[("active", ACCENT_HOVER), ("disabled", PANEL)],
        foreground=[("disabled", MUTED), ("active", TEXT)],
    )
    style.configure(
        "TEntry", fieldbackground=INPUT, foreground=TEXT,
        insertcolor=TEXT, bordercolor=BORDER, padding=8,
    )
    style.configure("TPanedwindow", background=BG)
    style.configure("TSeparator", background=BORDER)
    configure_treeview_style(root)


def attach_tooltip(widget, text, delay_ms=450):
    """Attach a lightweight matte-dark hover tooltip to a Tk/CTk widget."""
    message = str(text or "").strip()
    if not message or widget is None:
        return None
    state = {"tip": None, "after_id": None}

    def cancel():
        after_id = state["after_id"]
        if after_id is not None:
            state["after_id"] = None
            try:
                widget.after_cancel(after_id)
            except tk.TclError:
                pass

    def hide(_event=None):
        cancel()
        tip = state["tip"]
        if tip is not None:
            state["tip"] = None
            try:
                if tip.winfo_exists():
                    tip.destroy()
            except tk.TclError:
                pass

    def show():
        state["after_id"] = None
        if state["tip"] is not None:
            return
        try:
            if not widget.winfo_exists():
                return
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            tip.configure(bg=BORDER)
            label = tk.Label(
                tip,
                text=message,
                bg=INPUT,
                fg=TEXT,
                font=("Segoe UI", 10),
                justify="left",
                wraplength=280,
                padx=8,
                pady=5,
            )
            label.pack(padx=1, pady=1)
            tip.update_idletasks()
            tw = tip.winfo_reqwidth()
            th = tip.winfo_reqheight()
            sw = max(1, widget.winfo_screenwidth())
            sh = max(1, widget.winfo_screenheight())
            x = widget.winfo_rootx() + 10
            y = widget.winfo_rooty() + widget.winfo_height() + 6
            if x + tw > sw - 8:
                x = sw - tw - 8
            if y + th > sh - 8:
                y = widget.winfo_rooty() - th - 6
            x = max(8, x)
            y = max(8, y)
            tip.wm_geometry(f"+{x}+{y}")
            try:
                tip.attributes("-topmost", True)
            except tk.TclError:
                pass
            state["tip"] = tip
        except tk.TclError:
            state["tip"] = None

    def schedule(_event=None):
        cancel()
        try:
            state["after_id"] = widget.after(int(delay_ms), show)
        except tk.TclError:
            pass

    for seq, handler in (
        ("<Enter>", schedule),
        ("<Leave>", hide),
        ("<ButtonPress>", hide),
        ("<Destroy>", hide),
    ):
        try:
            widget.bind(seq, handler, add="+")
        except tk.TclError:
            pass
    return state
