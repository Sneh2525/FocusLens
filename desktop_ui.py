import json
import math
import time as clock
import tkinter as tk
import tkinter.font as tkfont
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from tkinter import ttk

import database
import main as main_module
import notifier
from config import POLL_INTERVAL_SECONDS
from importance_scoring import classify_priority
from tray_app import exit_requested, paused

BG = "#E8ECF1"
SIDEBAR = "#0E1726"
HERO = "#0E1726"
LIGHT_TEXT = "#F4F6FA"
DARK_MUTED = "#C3CCDA"
INK = "#0E1726"
MUTED = "#566074"
DIVIDER = "#CBD3DE"
PANEL = "#F6F8FA"
IDLE = "#D9DFE8"
AMBER = "#FFB52E"
COBALT = "#2B4BFF"
DEFAULT_DURATION_MINUTES = 25
SENSITIVITY_LABELS = {
    "urgent": "Urgent things only",
    "important": "Important things",
    "everything": "Everything useful",
}


def sort_today_suggestions(findings: list[dict]) -> list[dict]:
    """Rank suggestions by deferred state, importance, then urgency."""
    def score(finding, key):
        try:
            value = finding.get(key)
            return float(value) if value is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    return sorted(
        findings,
        key=lambda finding: (
            bool(finding.get("deferred")),
            -score(finding, "importance"),
            -score(finding, "urgency"),
            finding.get("created_at", 0),
        ),
    )


class FocusLensWindow:
    """Own the FocusLens window, pages, and user interactions."""

    def __init__(self, root):
        self.root = root
        self.root.title("FocusLens")
        self.root.geometry("1440x900")
        self.root.minsize(1100, 720)
        self.root.configure(bg=BG)
        self.selected_session_id = None
        self.sessions = []
        self.active_session = None
        self.today_items = []
        self.scheduled_items = []
        self.hero_finding = None
        self.focus_finding_id = None
        self.focus_end_at = None
        self.focus_after_id = None
        self._later_signature = None
        self._sessions_signature = None
        self.later_title_labels = []
        self.runtime_status_message = ""
        self._reason_visible = False
        self.current_page = "Today"
        self.sensitivity_var = tk.StringVar(value=database.get_alert_sensitivity())
        self._configure_styles()
        self._build_layout()
        self.refresh()

    def _configure_styles(self):
        style = ttk.Style()
        style.theme_use("clam")
        available_fonts = set(tkfont.families(self.root))
        self.heading_font = "Bricolage Grotesque" if "Bricolage Grotesque" in available_fonts else "Segoe UI"
        self.body_font = "Instrument Sans" if "Instrument Sans" in available_fonts else "Segoe UI"
        style.configure("Treeview", rowheight=38, font=(self.body_font, 10), background=PANEL, fieldbackground=PANEL, foreground=INK, borderwidth=0)
        style.map("Treeview", background=[("selected", COBALT)], foreground=[("selected", LIGHT_TEXT)])
        style.configure("Treeview.Heading", font=(self.body_font, 10, "bold"), background=BG, foreground=INK, padding=(7, 8))
        style.configure("Filter.TCombobox", font=(self.body_font, 11), padding=7, fieldbackground=PANEL, foreground=INK)
        style.map("Filter.TCombobox", fieldbackground=[("readonly", PANEL), ("focus", LIGHT_TEXT)], bordercolor=[("focus", COBALT)])

    def _build_layout(self):
        shell = tk.Frame(self.root, bg=BG)
        shell.pack(fill="both", expand=True)

        self.sidebar = tk.Frame(shell, bg=SIDEBAR, width=216)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self.right_panel = tk.Frame(shell, bg=PANEL, width=300, highlightthickness=1, highlightbackground=DIVIDER)
        self.right_panel.pack(side="right", fill="y")
        self.right_panel.pack_propagate(False)
        self.main_column = tk.Frame(shell, bg=BG)
        self.main_column.pack(side="left", fill="both", expand=True)
        self.runtime_status_banner = tk.Label(
            self.main_column, text="", bg="#FFF1E6", fg="#793B00",
            font=(self.body_font, 10, "bold"), anchor="w", justify="left",
            wraplength=700, padx=12, pady=8,
        )
        self.main_column.grid_rowconfigure(0, weight=1)
        self.main_column.grid_columnconfigure(0, weight=1)
        self.page_host = tk.Frame(self.main_column, bg=BG)
        self.page_host.pack(fill="both", expand=True, padx=26, pady=22)
        self.page_host.grid_rowconfigure(0, weight=1)
        self.page_host.grid_columnconfigure(0, weight=1)
        self.pages = {}
        self.nav_buttons = {}
        self._build_sidebar()
        self._build_today_page()
        self._build_history_pages()
        self._build_settings_page()
        self._build_right_panel()
        self.main_column.bind("<Configure>", self._on_main_resize, add="+")
        self.root.bind("<Configure>", self._on_resize, add="+")
        self.root.bind_all("<Tab>", self._focus_next_control, add="+")
        self.root.bind_all("<Shift-Tab>", self._focus_previous_control, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.show_page("Today")

    def _build_sidebar(self):
        brand = tk.Frame(self.sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=20, pady=(28, 34))
        logo = tk.Canvas(brand, width=20, height=20, bg=SIDEBAR, highlightthickness=0)
        logo.create_oval(3, 3, 17, 17, outline=AMBER, width=3)
        logo.pack(side="left", padx=(0, 9))
        tk.Label(brand, text="FocusLens", bg=SIDEBAR, fg=LIGHT_TEXT, font=(self.heading_font, 16, "bold")).pack(side="left")

        nav = tk.Frame(self.sidebar, bg=SIDEBAR)
        nav.pack(fill="x", padx=12)
        for page_name in ("Today", "Sessions", "All findings", "Settings"):
            button = tk.Button(
                nav, text=page_name, anchor="w", command=lambda name=page_name: self.show_page(name),
                font=(self.body_font, 12, "bold"), padx=14, pady=13, relief="flat", borderwidth=0,
                bg=SIDEBAR, fg=DARK_MUTED, activebackground=LIGHT_TEXT, activeforeground=INK,
                highlightthickness=2, highlightbackground=SIDEBAR, highlightcolor=COBALT,
                cursor="hand2", takefocus=True,
            )
            button.pack(fill="x", pady=3)
            self.nav_buttons[page_name] = button

        footer = tk.Frame(self.sidebar, bg=SIDEBAR)
        footer.pack(side="bottom", fill="x", padx=18, pady=20)
        self.sidebar_status_label = tk.Label(
            footer, text="Watching quietly. Model runs on this PC.", bg=SIDEBAR,
            fg=DARK_MUTED, font=(self.body_font, 11), justify="left", wraplength=178,
        )
        self.sidebar_status_label.pack(anchor="w", pady=(0, 12))
        self.pause_button = self._make_button(
            footer, "Pause monitoring", self.toggle_pause, bg=SIDEBAR,
            fg=LIGHT_TEXT, outline=True, fill=True,
        )
        self.reset_button = self._make_button(
            footer, "Reset session", self.reset_session, bg=SIDEBAR,
            fg=DARK_MUTED, outline=True, fill=False,
        )
        self._sync_pause_state()

    def _build_today_page(self):
        page = tk.Frame(self.page_host, bg=BG)
        page.grid(row=0, column=0, sticky="nsew")
        self.pages["Today"] = page

        self.date_label = tk.Label(page, text="", bg=BG, fg=MUTED, font=(self.body_font, 12))
        self.date_label.pack(anchor="w")
        tk.Label(page, text="What to do with today", bg=BG, fg=INK, font=(self.heading_font, 33, "bold")).pack(anchor="w", pady=(2, 14))

        tk.Label(page, text="TODAY'S TIMELINE", bg=BG, fg=MUTED, font=(self.body_font, 10, "bold")).pack(anchor="w", pady=(0, 4))
        self.timeline_canvas = tk.Canvas(page, height=76, bg=BG, highlightthickness=0, takefocus=False)
        self.timeline_canvas.pack(fill="x")
        self.timeline_canvas.bind("<Configure>", self._draw_timeline)
        self.timeline_legend = tk.Label(page, text="", bg=BG, fg=MUTED, font=(self.body_font, 10), anchor="w", justify="left", wraplength=750)
        self.timeline_legend.pack(fill="x", pady=(0, 12))

        self.hero_frame = tk.Frame(page, bg=HERO, padx=22, pady=18, highlightthickness=1, highlightbackground=HERO)
        self.hero_frame.pack(fill="x", pady=(0, 16))
        hero_meta = tk.Frame(self.hero_frame, bg=HERO)
        hero_meta.pack(fill="x")
        self.hero_kicker = tk.Label(hero_meta, text="DO THIS NEXT", bg=HERO, fg=AMBER, font=(self.body_font, 11, "bold"))
        self.hero_kicker.pack(side="left")
        self.focus_timer_label = tk.Label(hero_meta, text="", bg=HERO, fg=DARK_MUTED, font=(self.body_font, 11, "bold"))
        self.focus_timer_label.pack(side="right")
        self.hero_title_label = tk.Label(self.hero_frame, text="", bg=HERO, fg=LIGHT_TEXT, font=(self.heading_font, 28, "bold"), anchor="w", justify="left", wraplength=700)
        self.hero_title_label.pack(fill="x", pady=(10, 6))
        self.hero_empty_label = tk.Label(self.hero_frame, text="", bg=HERO, fg=LIGHT_TEXT, font=(self.body_font, 13), anchor="w", justify="left", wraplength=700)
        self.hero_reason_label = tk.Label(self.hero_frame, text="", bg=HERO, fg=DARK_MUTED, font=(self.body_font, 12), anchor="w", justify="left", wraplength=700)
        self.hero_reason_label.pack(fill="x", pady=(0, 10))
        self.reason_detail_label = tk.Label(self.hero_frame, text="", bg=HERO, fg=LIGHT_TEXT, font=(self.body_font, 12), anchor="w", justify="left", wraplength=700)
        self.source_apps_frame = tk.Frame(self.hero_frame, bg=HERO)
        self.source_apps_frame.pack(fill="x", pady=(0, 12))
        self.hero_actions = tk.Frame(self.hero_frame, bg=HERO)
        self.hero_actions.pack(fill="x")
        self.start_focus_button = self._make_button(
            self.hero_actions, "Start focus block", self._start_focus_block,
            bg=AMBER, fg=INK,
        )
        self.start_focus_button.pack(side="left", padx=(0, 8))
        self.not_now_button = self._make_button(
            self.hero_actions, "Not now", self._defer_hero,
            bg=HERO, fg=LIGHT_TEXT, outline=True,
        )
        self.not_now_button.pack(side="left", padx=(0, 8))
        self.why_button = self._make_button(
            self.hero_actions, "Why this?", self._toggle_reason,
            bg=HERO, fg="#95A7FF", text_button=True,
        )
        self.why_button.pack(side="left")

        later_header = tk.Frame(page, bg=BG)
        later_header.pack(fill="x", pady=(0, 4))
        tk.Label(later_header, text="Later today", bg=BG, fg=INK, font=(self.heading_font, 19, "bold")).pack(side="left")
        self.later_count_label = tk.Label(later_header, text="", bg=BG, fg=MUTED, font=(self.body_font, 11))
        self.later_count_label.pack(side="right")
        later_body = tk.Frame(page, bg=BG)
        later_body.pack(fill="both", expand=True)
        self.later_canvas = tk.Canvas(later_body, bg=BG, highlightthickness=0, takefocus=False)
        self.later_canvas.pack(side="left", fill="both", expand=True)
        self.later_scrollbar = ttk.Scrollbar(later_body, orient="vertical", command=self.later_canvas.yview)
        self.later_canvas.configure(yscrollcommand=self.later_scrollbar.set)
        self.later_rows_frame = tk.Frame(self.later_canvas, bg=BG)
        self.later_canvas_window = self.later_canvas.create_window(
            (0, 0), window=self.later_rows_frame, anchor="nw"
        )
        self.later_rows_frame.bind("<Configure>", self._resize_later_scroll_region)
        self.later_canvas.bind("<Configure>", self._resize_later_content)
        self.later_canvas.bind(
            "<MouseWheel>",
            lambda event: self.later_canvas.yview_scroll(-int(event.delta / 120), "units"),
        )

    def _build_history_pages(self):
        sessions_page = tk.Frame(self.page_host, bg=BG)
        sessions_page.grid(row=0, column=0, sticky="nsew")
        self.pages["Sessions"] = sessions_page
        tk.Label(sessions_page, text="Sessions", bg=BG, fg=INK, font=(self.heading_font, 33, "bold")).pack(anchor="w", pady=(0, 16))
        history_body = tk.Frame(sessions_page, bg=BG)
        history_body.pack(fill="both", expand=True)
        sessions_panel = tk.Frame(history_body, bg=PANEL, width=330)
        sessions_panel.pack(side="left", fill="y", padx=(0, 12))
        sessions_panel.pack_propagate(False)
        tk.Label(sessions_panel, text="Work sessions", bg=PANEL, fg=INK, font=(self.body_font, 13, "bold")).pack(anchor="w", padx=14, pady=(14, 10))
        tree_frame = tk.Frame(sessions_panel, bg=PANEL)
        tree_frame.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        tree_focus_frame = tk.Frame(
            tree_frame, bg=PANEL, highlightthickness=2,
            highlightbackground=DIVIDER, highlightcolor=COBALT,
        )
        tree_focus_frame.pack(side="left", fill="both", expand=True)
        self.sessions_tree = ttk.Treeview(tree_focus_frame, columns=("status", "started", "suggestions"), show="tree headings", selectmode="browse", takefocus=True)
        self.sessions_tree.bind(
            "<FocusIn>", lambda _event: tree_focus_frame.configure(highlightbackground=COBALT)
        )
        self.sessions_tree.bind(
            "<FocusOut>", lambda _event: tree_focus_frame.configure(highlightbackground=DIVIDER)
        )
        self.sessions_tree.heading("#0", text="Session")
        self.sessions_tree.heading("status", text="Status")
        self.sessions_tree.heading("started", text="Started")
        self.sessions_tree.heading("suggestions", text="Items")
        self.sessions_tree.column("#0", width=145, minwidth=105, anchor="w")
        self.sessions_tree.column("status", width=68, minwidth=58, anchor="center")
        self.sessions_tree.column("started", width=82, minwidth=72, anchor="center")
        self.sessions_tree.column("suggestions", width=50, minwidth=42, anchor="center")
        tree_scrollbar = ttk.Scrollbar(tree_frame, orient="vertical", command=self.sessions_tree.yview)
        self.sessions_tree.configure(yscrollcommand=tree_scrollbar.set)
        self.sessions_tree.pack(side="left", fill="both", expand=True)
        tree_scrollbar.pack(side="right", fill="y")
        self.sessions_tree.bind("<<TreeviewSelect>>", self.select_session)

        session_findings_panel = tk.Frame(history_body, bg=PANEL)
        session_findings_panel.pack(side="left", fill="both", expand=True)
        self.session_findings_title = tk.Label(session_findings_panel, text="Messages in selected session", bg=PANEL, fg=INK, font=(self.body_font, 13, "bold"))
        self.session_findings_title.pack(anchor="w", padx=16, pady=(14, 8))
        self.findings_text = self._make_findings_text(session_findings_panel)

        all_page = tk.Frame(self.page_host, bg=BG)
        all_page.grid(row=0, column=0, sticky="nsew")
        self.pages["All findings"] = all_page
        all_header = tk.Frame(all_page, bg=BG)
        all_header.pack(fill="x", pady=(0, 12))
        tk.Label(all_header, text="All findings", bg=BG, fg=INK, font=(self.heading_font, 33, "bold")).pack(side="left")
        self.all_findings_count = tk.Label(all_header, text="", bg=BG, fg=MUTED, font=(self.body_font, 11))
        self.all_findings_count.pack(side="right", anchor="s", pady=10)
        filters = tk.Frame(all_page, bg=BG)
        filters.pack(fill="x", pady=(0, 12))
        self.app_filter = tk.StringVar(value="All apps")
        self.priority_filter = tk.StringVar(value="All priorities")
        self.date_filter = tk.StringVar(value="Any time")
        self.app_filter_combo = self._filter_control(filters, "App", self.app_filter, ("All apps",), 15)
        self.priority_filter_combo = self._filter_control(filters, "Priority", self.priority_filter, ("All priorities", "Action needed", "Review", "For your information"), 20)
        self.date_filter_combo = self._filter_control(filters, "Date", self.date_filter, ("Any time", "Today", "Last 7 days"), 12)
        for combo in (self.app_filter_combo, self.priority_filter_combo, self.date_filter_combo):
            combo.bind("<<ComboboxSelected>>", self.on_filter_change)
        self.all_findings_text = self._make_findings_text(all_page)

    def _build_settings_page(self):
        page = tk.Frame(self.page_host, bg=BG)
        page.grid(row=0, column=0, sticky="nsew")
        self.pages["Settings"] = page
        tk.Label(page, text="Settings", bg=BG, fg=INK, font=(self.heading_font, 33, "bold")).pack(anchor="w", pady=(0, 8))
        tk.Label(page, text="Choose when FocusLens can interrupt your work.", bg=BG, fg=MUTED, font=(self.body_font, 12)).pack(anchor="w", pady=(0, 18))
        surface = tk.Frame(page, bg=PANEL, padx=20, pady=18)
        surface.pack(fill="x", anchor="n")
        self._build_sensitivity_controls(surface)

    def _build_right_panel(self):
        content = tk.Frame(self.right_panel, bg=PANEL)
        content.pack(fill="both", expand=True, padx=18, pady=20)
        self.session_context_title = tk.Label(content, text="No active session", bg=PANEL, fg=INK, font=(self.heading_font, 18, "bold"), anchor="w")
        self.session_context_title.pack(fill="x")
        self.session_age_label = tk.Label(content, text="", bg=PANEL, fg=MUTED, font=(self.body_font, 11), anchor="w")
        self.session_age_label.pack(fill="x", pady=(4, 8))
        self.session_work_label = tk.Label(content, text="", bg=PANEL, fg=INK, font=(self.body_font, 12), anchor="w", justify="left", wraplength=255)
        self.session_work_label.pack(fill="x", pady=(0, 14))
        self.runtime_status_label = tk.Label(content, text="", bg="#FFF1E6", fg="#793B00", font=(self.body_font, 10, "bold"), anchor="w", justify="left", wraplength=255)
        self.session_apps_divider = tk.Frame(content, bg=DIVIDER, height=1)
        self.session_apps_divider.pack(fill="x", pady=(0, 14))
        tk.Label(content, text="Apps in this session", bg=PANEL, fg=INK, font=(self.body_font, 12, "bold"), anchor="w").pack(fill="x", pady=(0, 8))
        self.session_apps_frame = tk.Frame(content, bg=PANEL)
        self.session_apps_frame.pack(fill="x")
        tk.Frame(content, bg=DIVIDER, height=1).pack(fill="x", pady=14)
        sensitivity_surface = tk.Frame(content, bg=PANEL)
        sensitivity_surface.pack(fill="x")
        self._build_sensitivity_controls(sensitivity_surface)
        tk.Frame(content, bg=DIVIDER, height=1).pack(fill="x", pady=14)
        tk.Label(content, text="Earlier sessions", bg=PANEL, fg=INK, font=(self.body_font, 12, "bold"), anchor="w").pack(fill="x", pady=(0, 8))
        self.earlier_sessions_frame = tk.Frame(content, bg=PANEL)
        self.earlier_sessions_frame.pack(fill="x")
        self.see_sessions_button = self._make_button(
            content, "See all sessions", lambda: self.show_page("Sessions"),
            bg=PANEL, fg=COBALT, text_button=True,
        )
        self.see_sessions_button.pack(anchor="w", pady=(10, 0))

    def _build_sensitivity_controls(self, parent):
        tk.Label(parent, text="Interrupt me for", bg=parent.cget("bg"), fg=INK, font=(self.body_font, 12, "bold"), anchor="w").pack(fill="x", pady=(0, 6))
        for value, label in SENSITIVITY_LABELS.items():
            radio = tk.Radiobutton(
                parent, text=label, value=value, variable=self.sensitivity_var,
                command=self._change_sensitivity, anchor="w", bg=parent.cget("bg"), fg=INK,
                activebackground=parent.cget("bg"), activeforeground=INK, selectcolor=COBALT,
                font=(self.body_font, 11), padx=2, pady=10, relief="flat", borderwidth=0,
                highlightthickness=2, highlightbackground=parent.cget("bg"), highlightcolor=COBALT,
                takefocus=True,
            )
            radio.pack(fill="x", anchor="w")

    def _make_findings_text(self, parent):
        text = tk.Text(
            parent, wrap="word", bg=PANEL, fg=INK, relief="flat", font=(self.body_font, 12),
            padx=16, pady=12, state="disabled", takefocus=True, highlightthickness=2,
            highlightbackground=DIVIDER, highlightcolor=COBALT,
        )
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        text.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=(0, 8))
        scrollbar.pack(side="right", fill="y", padx=(0, 8), pady=(0, 8))
        text.tag_configure("app", foreground=INK, font=(self.body_font, 12, "bold"), spacing1=10, spacing3=3)
        text.tag_configure("action", foreground="#8A301F", font=(self.body_font, 11, "bold"), spacing1=5)
        text.tag_configure("review", foreground="#714900", font=(self.body_font, 11, "bold"), spacing1=5)
        text.tag_configure("fyi", foreground=MUTED, font=(self.body_font, 11, "bold"), spacing1=5)
        text.tag_configure("timestamp", foreground=MUTED, font=(self.body_font, 10))
        text.tag_configure("muted", foreground=MUTED)
        return text

    def _filter_control(self, parent, label, variable, values, width):
        control = tk.Frame(parent, bg=BG)
        control.pack(side="left", padx=(0, 12))
        tk.Label(control, text=label, bg=BG, fg=MUTED, font=(self.body_font, 10, "bold")).pack(anchor="w", pady=(0, 4))
        combo = ttk.Combobox(control, textvariable=variable, values=values, width=width, state="readonly", style="Filter.TCombobox", takefocus=True)
        combo.pack(anchor="w", ipady=3)
        return combo

    def _make_button(self, parent, text, command, *, bg, fg, outline=False, fill=False, text_button=False):
        border = DIVIDER if outline else bg
        button = tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg, activebackground=bg,
            activeforeground=fg, relief="flat", borderwidth=0, padx=14,
            pady=12, font=(self.body_font, 11, "normal" if text_button else "bold"),
            cursor="hand2", takefocus=True, highlightthickness=2,
            highlightbackground=border, highlightcolor=COBALT,
        )
        if fill:
            button.pack(fill="x")
        return button

    def _on_resize(self, event):
        if event.widget is not self.root:
            return
        should_show = event.width >= 1000
        is_visible = bool(self.right_panel.winfo_manager())
        if should_show and not is_visible:
            self.right_panel.pack(side="right", fill="y", before=self.main_column)
        elif not should_show and is_visible:
            self.right_panel.pack_forget()
        self._sync_runtime_status_visibility()

    def _on_main_resize(self, event):
        if event.widget is not self.main_column:
            return
        self.timeline_legend.configure(wraplength=max(240, event.width - 70))
        width = max(240, event.width - 70)
        self.hero_title_label.configure(wraplength=width)
        self.hero_reason_label.configure(wraplength=width)
        self.reason_detail_label.configure(wraplength=width)
        self.runtime_status_banner.configure(wraplength=width)
        for label in self.later_title_labels:
            if label.winfo_exists():
                label.configure(wraplength=max(200, event.width - 510))

    def show_page(self, page_name):
        self.current_page = page_name
        self.pages[page_name].tkraise()
        for name, button in self.nav_buttons.items():
            active = name == page_name
            button.configure(
                bg=LIGHT_TEXT if active else SIDEBAR,
                fg=INK if active else DARK_MUTED,
                highlightbackground=LIGHT_TEXT if active else SIDEBAR,
            )
        if page_name in ("Sessions", "All findings"):
            self.refresh_findings()

    def _focusable_controls(self):
        controls = [*self.nav_buttons.values(), self.pause_button]
        if self.current_page == "Today":
            if self.hero_finding:
                controls.extend((self.start_focus_button, self.not_now_button, self.why_button))
            controls.extend(
                item for item in self._descendants(self.later_rows_frame)
                if isinstance(item, tk.Button) and item.cget("text") == "Skip"
            )
        elif self.current_page == "Sessions":
            controls.extend((self.sessions_tree, self.findings_text))
        elif self.current_page == "All findings":
            controls.extend((self.app_filter_combo, self.priority_filter_combo, self.date_filter_combo, self.all_findings_text))
        elif self.current_page == "Settings":
            controls.extend(
                item for item in self._descendants(self.pages["Settings"])
                if isinstance(item, tk.Radiobutton)
            )

        if self.right_panel.winfo_manager():
            controls.extend(
                item for item in self._descendants(self.right_panel)
                if isinstance(item, tk.Radiobutton)
            )
            controls.append(self.see_sessions_button)
        return [
            item for item in controls
            if item.winfo_exists()
            and item.winfo_ismapped()
            and self._is_enabled_control(item)
        ]

    def _is_enabled_control(self, widget):
        if isinstance(widget, tk.Text):
            return True
        try:
            return str(widget.cget("state")) != "disabled"
        except tk.TclError:
            return True

    def _descendants(self, widget):
        children = list(widget.winfo_children())
        for child in tuple(children):
            children.extend(self._descendants(child))
        return children

    def _focus_next_control(self, _event=None):
        return self._traverse_focus(1)

    def _focus_previous_control(self, _event=None):
        return self._traverse_focus(-1)

    def _traverse_focus(self, direction):
        controls = self._focusable_controls()
        if not controls:
            return "break"
        current = self.root.focus_get()
        try:
            current_index = controls.index(current)
        except ValueError:
            current_index = -1 if direction > 0 else 0
        controls[(current_index + direction) % len(controls)].focus_set()
        return "break"

    def _sync_pause_state(self):
        is_paused = paused.is_set()
        self.pause_button.configure(text="Resume monitoring" if is_paused else "Pause monitoring")
        self.sidebar_status_label.configure(
            text="Monitoring is paused." if is_paused else "Watching quietly. Model runs on this PC."
        )

    def toggle_pause(self):
        if paused.is_set():
            paused.clear()
        else:
            paused.set()
        self._sync_pause_state()

    def reset_session(self):
        """Close the active session; the next capture will open a new one."""
        main_module.reset_session()
        self.refresh()

    def close(self):
        self.root.destroy()

    def _change_sensitivity(self):
        database.set_alert_sensitivity(self.sensitivity_var.get())

    def _safe_score(self, finding, key):
        try:
            return float(finding.get(key) if finding.get(key) is not None else 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _source_apps(self, finding):
        raw_apps = finding.get("source_apps")
        if isinstance(raw_apps, str):
            try:
                raw_apps = json.loads(raw_apps)
            except (TypeError, ValueError):
                raw_apps = []
        if not isinstance(raw_apps, (list, tuple)):
            raw_apps = []
        apps = [str(app).strip() for app in raw_apps if str(app).strip()]
        if not apps and finding.get("app_name"):
            apps = [str(finding["app_name"])]
        return list(dict.fromkeys(apps)) or ["Unknown app"]

    def _task_title(self, finding, limit=96):
        text = " ".join(str(finding.get("text") or "Suggested follow-up").split())
        sentence_end = text.find(". ")
        if 0 < sentence_end < limit:
            text = text[:sentence_end + 1]
        return text if len(text) <= limit else text[:limit - 1].rstrip() + "..."

    def _importance_label(self, finding):
        score = self._safe_score(finding, "importance")
        if score >= 0.75:
            return "High"
        if score >= 0.45:
            return "Medium"
        return "Low"

    def _make_schedule(self, findings):
        now = datetime.now(timezone.utc).astimezone()
        day_start = datetime.combine(now.date(), time(9, 0), tzinfo=now.tzinfo)
        day_end = datetime.combine(now.date(), time(19, 0), tzinfo=now.tzinfo)
        cursor = max(day_start, now + timedelta(minutes=15))
        scheduled = []
        for finding in findings[:4]:
            if cursor >= day_end:
                break
            item = dict(finding)
            try:
                duration = int(item.get("estimated_duration_minutes") or DEFAULT_DURATION_MINUTES)
            except (TypeError, ValueError):
                duration = DEFAULT_DURATION_MINUTES
            duration = min(180, max(1, duration))
            item["_planned_start"] = cursor
            item["_planned_end"] = min(day_end, cursor + timedelta(minutes=duration))
            scheduled.append(item)
            cursor += timedelta(minutes=duration + 5)
        return scheduled

    def refresh(self):
        if exit_requested.is_set():
            self.close()
            return
        self._sync_pause_state()
        self._refresh_data()
        self.root.after(max(3000, int(POLL_INTERVAL_SECONDS * 1000)), self.refresh)

    def _refresh_data(self):
        self.sessions = database.get_dashboard_data()
        self.active_session = next((session for session in self.sessions if session["ended_at"] is None), None)
        session_ids = [session["id"] for session in self.sessions]
        if self.selected_session_id not in session_ids:
            self.selected_session_id = self.active_session["id"] if self.active_session else (session_ids[0] if session_ids else None)
        self._refresh_sessions_tree()

        if self.active_session:
            today = datetime.now(timezone.utc).astimezone()
            today_start = datetime.combine(
                today.date(), time.min, tzinfo=today.tzinfo
            ).timestamp()
            open_findings = [
                dict(finding) for finding in self.active_session["findings"]
                if finding["created_at"] >= today_start
                and not finding.get("dismissed")
                and not finding.get("completed")
            ]
            open_findings = sort_today_suggestions(open_findings)
        else:
            open_findings = []
        self.today_items = open_findings
        self.scheduled_items = self._make_schedule(open_findings)
        self._render_today()
        self._render_right_panel()
        self.refresh_findings(self.sessions)

    def _refresh_sessions_tree(self):
        rows = []
        for session in self.sessions:
            session_id = session["id"]
            started = datetime.fromtimestamp(
                session["started_at"], tz=timezone.utc
            ).astimezone().strftime("%H:%M")
            status = "Active" if session["ended_at"] is None else "Closed"
            title = (session.get("summary") or "Session " + str(session_id)).replace("\n", " ")[:30]
            rows.append((session_id, title, status, started, len(session["findings"])))
        signature = tuple(rows)
        if signature == self._sessions_signature:
            return
        self._sessions_signature = signature
        self.sessions_tree.delete(*self.sessions_tree.get_children())
        for session_id, title, status, started, finding_count in rows:
            self.sessions_tree.insert(
                "", "end", iid=str(session_id), text=title,
                values=(status, started, finding_count),
            )
        if self.selected_session_id is not None:
            item_id = str(self.selected_session_id)
            if self.sessions_tree.exists(item_id):
                self.sessions_tree.selection_set(item_id)

    def _render_today(self):
        now = datetime.now(timezone.utc).astimezone()
        self.date_label.configure(text=f"{now:%A}, {now.day} {now:%B}")
        self._render_hero()
        self._render_later()
        self._draw_timeline()

    def _render_hero(self):
        self.hero_finding = next(
            (item for item in self.today_items if not item.get("deferred")), None
        )
        finding = self.hero_finding
        if not finding:
            self.hero_title_label.pack_forget()
            self.hero_reason_label.pack_forget()
            self.reason_detail_label.pack_forget()
            self.source_apps_frame.pack_forget()
            self.hero_actions.pack_forget()
            self.hero_empty_label.configure(
                text=(
                    "Nothing to suggest yet. Keep working and FocusLens will pick up your next task."
                    if not self.today_items
                    else "No new suggestions right now. Deferred items remain below."
                )
            )
            if not self.hero_empty_label.winfo_manager():
                self.hero_empty_label.pack(fill="x", pady=(12, 2))
            self.focus_timer_label.configure(text="")
            return

        self.hero_empty_label.pack_forget()
        if not self.hero_title_label.winfo_manager():
            self.hero_title_label.pack(fill="x", pady=(10, 6))
        if not self.hero_reason_label.winfo_manager():
            self.hero_reason_label.pack(fill="x", pady=(0, 10))
        if not self.source_apps_frame.winfo_manager():
            self.source_apps_frame.pack(fill="x", pady=(0, 12))
        if not self.hero_actions.winfo_manager():
            self.hero_actions.pack(fill="x")

        duration = finding.get("estimated_duration_minutes") or DEFAULT_DURATION_MINUTES
        self.hero_kicker.configure(text=f"DO THIS NEXT - ABOUT {duration} MINUTES")
        self.hero_title_label.configure(text=self._task_title(finding), wraplength=max(300, self.main_column.winfo_width() - 390))
        apps = self._source_apps(finding)
        app_context = ", ".join(apps)
        self.hero_reason_label.configure(
            text=f"From your current session in {app_context}; this is the highest-ranked task not already deferred."
        )
        self.reason_detail_label.configure(text=str(finding.get("text") or "No additional reasoning is available."), wraplength=max(300, self.main_column.winfo_width() - 390))
        for child in self.source_apps_frame.winfo_children():
            child.destroy()
        for app in apps:
            tk.Label(
                self.source_apps_frame, text=app, bg="#1B2739", fg=DARK_MUTED,
                font=(self.body_font, 10, "bold"), padx=9, pady=5,
            ).pack(side="left", padx=(0, 6))

        if self._reason_visible:
            if not self.reason_detail_label.winfo_manager():
                self.reason_detail_label.pack(fill="x", pady=(0, 12), before=self.source_apps_frame)
            self.why_button.configure(text="Hide reasoning")
        else:
            self.reason_detail_label.pack_forget()
            self.why_button.configure(text="Why this?")
        focus_running = self.focus_end_at is not None
        self.start_focus_button.configure(state="disabled" if focus_running else "normal")
        self.not_now_button.configure(state="disabled" if focus_running else "normal")
        if not focus_running:
            self.focus_timer_label.configure(text="")

    def _render_later(self):
        hero_id = self.hero_finding["id"] if self.hero_finding else None
        later_items = [item for item in self.today_items if item["id"] != hero_id]
        signature = tuple(
            (item["id"], bool(item.get("deferred")), self._safe_score(item, "importance"), self._safe_score(item, "urgency"))
            for item in later_items
        )
        self.later_count_label.configure(text=f"{len(later_items)} items")
        if signature == self._later_signature:
            return
        self._later_signature = signature
        for child in self.later_rows_frame.winfo_children():
            child.destroy()
        self.later_title_labels = []
        if not later_items:
            tk.Label(self.later_rows_frame, text="Nothing else is queued.", bg=BG, fg=MUTED, font=(self.body_font, 12), anchor="w").pack(fill="x", pady=12)
            return

        planned_by_id = {item["id"]: item for item in self.scheduled_items}
        for index, finding in enumerate(later_items):
            row = tk.Frame(self.later_rows_frame, bg=BG)
            row.pack(fill="x")
            plan = planned_by_id.get(finding["id"])
            planned_start = plan.get("_planned_start") if plan else None
            time_text = planned_start.strftime("%I:%M %p").lstrip("0") if planned_start else "Anytime"
            tk.Label(row, text=time_text, bg=BG, fg=MUTED, font=(self.body_font, 10), width=9, anchor="w").pack(side="left", anchor="n", pady=10)
            text_column = tk.Frame(row, bg=BG)
            text_column.pack(side="left", fill="x", expand=True, padx=(8, 10), pady=8)
            title_label = tk.Label(
                text_column, text=self._task_title(finding, 90), bg=BG, fg=INK,
                font=(self.body_font, 14, "bold"), anchor="w", justify="left",
                wraplength=max(220, self.main_column.winfo_width() - 510),
            )
            title_label.pack(fill="x", anchor="w")
            self.later_title_labels.append(title_label)
            app_context = ", ".join(self._source_apps(finding))
            reason = f"From {app_context}" + (" - moved down" if finding.get("deferred") else "")
            tk.Label(text_column, text=reason, bg=BG, fg=MUTED, font=(self.body_font, 11), anchor="w").pack(fill="x", anchor="w", pady=(2, 0))
            tk.Label(row, text=self._importance_label(finding), bg=BG, fg=INK, font=(self.body_font, 11, "bold"), width=8, anchor="center").pack(side="left", pady=10)
            skip = self._make_button(row, "Skip", lambda item_id=finding["id"]: self._skip_finding(item_id), bg=BG, fg=INK, outline=True)
            skip.pack(side="right", padx=(8, 0), pady=4)
            if index < len(later_items) - 1:
                tk.Frame(self.later_rows_frame, bg=DIVIDER, height=1).pack(fill="x", pady=(0, 2))

    def _draw_timeline(self, _event=None):
        if not hasattr(self, "timeline_canvas"):
            return
        canvas = self.timeline_canvas
        width = canvas.winfo_width()
        if width < 20:
            return
        canvas.delete("all")
        left, right = 8, width - 8
        bar_width = right - left
        bar_top, bar_bottom = 30, 48
        canvas.create_rectangle(left, bar_top, right, bar_bottom, fill=IDLE, outline=IDLE)
        now = datetime.now(timezone.utc).astimezone()
        day_start = datetime.combine(now.date(), time(9, 0), tzinfo=now.tzinfo)
        total_minutes = 10 * 60

        def to_x(moment):
            minutes = (moment - day_start).total_seconds() / 60
            return left + max(0, min(total_minutes, minutes)) / total_minutes * bar_width

        now_x = to_x(now)
        now_width = max(10, bar_width * 15 / total_minutes)
        canvas.create_rectangle(now_x, bar_top - 4, min(right, now_x + now_width), bar_bottom + 4, fill=AMBER, outline=AMBER)
        canvas.create_text(max(left + 15, min(right - 14, now_x + now_width / 2)), 15, text="Now", fill=INK, font=(self.body_font, 9, "bold"))
        colors = (COBALT, SIDEBAR, SIDEBAR, SIDEBAR)
        for index, item in enumerate(self.scheduled_items):
            start = item.get("_planned_start")
            end = item.get("_planned_end")
            if not start or not end or end <= start:
                continue
            x1 = to_x(start)
            x2 = max(x1 + 9, to_x(end))
            canvas.create_rectangle(x1, bar_top, min(right, x2), bar_bottom, fill=colors[min(index, len(colors) - 1)], outline=colors[min(index, len(colors) - 1)])
            if x2 - x1 >= 15:
                canvas.create_text((x1 + min(right, x2)) / 2, (bar_top + bar_bottom) / 2, text=str(index + 1), fill=LIGHT_TEXT, font=(self.body_font, 9, "bold"))
        for hour in range(9, 20):
            tick = left + (hour - 9) / 10 * bar_width
            anchor = "center" if hour < 19 else "e"
            canvas.create_line(tick, bar_bottom + 5, tick, bar_bottom + 9, fill=MUTED)
            canvas.create_text(tick, 66, text=f"{hour}:00", fill=MUTED, font=(self.body_font, 9), anchor=anchor)
        legend = [f"{index + 1} {self._task_title(item, 36)}" for index, item in enumerate(self.scheduled_items)]
        self.timeline_legend.configure(text="    ".join(legend))

    def _render_right_panel(self):
        session = self.active_session
        if not session:
            self.session_context_title.configure(text="No active session")
            self.session_age_label.configure(text="")
            self.session_work_label.configure(text="Monitoring will show context here when a work session starts.")
            findings = []
        else:
            self.session_context_title.configure(text=f"Session {session['id']}")
            elapsed = max(0, int((clock.time() - session["started_at"]) / 60))
            self.session_age_label.configure(text=f"Started {elapsed} minutes ago")
            recent = session["findings"][0] if session["findings"] else None
            self.session_work_label.configure(
                text=self._task_title(recent, 100) if recent else "Work in progress"
            )
            findings = session["findings"]

        statuses = [
            database.get_runtime_status(component)
            for component in ("capture", "ollama", "cloud")
        ]
        self.runtime_status_message = "\n".join(message for message in statuses if message)
        self._sync_runtime_status_visibility()

        for child in self.session_apps_frame.winfo_children():
            child.destroy()
        app_context = {}
        for finding in findings:
            for app in self._source_apps(finding):
                app_context.setdefault(app, self._task_title(finding, 54))
        if not app_context:
            tk.Label(self.session_apps_frame, text="No app details yet.", bg=PANEL, fg=MUTED, font=(self.body_font, 11), anchor="w").pack(fill="x")
        for app, detail in list(app_context.items())[:5]:
            row = tk.Frame(self.session_apps_frame, bg=PANEL)
            row.pack(fill="x", pady=5)
            row.grid_columnconfigure(1, weight=1)
            tk.Label(row, text=app, bg=PANEL, fg=INK, font=(self.body_font, 10, "bold"), anchor="w").grid(row=0, column=0, sticky="nw", padx=(0, 8))
            tk.Label(row, text=detail, bg=PANEL, fg=MUTED, font=(self.body_font, 10), anchor="e", justify="right", wraplength=145).grid(row=0, column=1, sticky="new")

        for child in self.earlier_sessions_frame.winfo_children():
            child.destroy()
        closed_sessions = [item for item in self.sessions if item["ended_at"] is not None][:3]
        if not closed_sessions:
            tk.Label(self.earlier_sessions_frame, text="No earlier sessions yet.", bg=PANEL, fg=MUTED, font=(self.body_font, 10), anchor="w").pack(fill="x")
        for item in closed_sessions:
            kept = sum(not finding.get("dismissed") and not finding.get("completed") for finding in item["findings"])
            summary = (item.get("summary") or f"Session {item['id']}").replace("\n", " ")[:26]
            tk.Label(self.earlier_sessions_frame, text=f"{summary}\n{kept} suggestions kept", bg=PANEL, fg=MUTED, font=(self.body_font, 10), anchor="w", justify="left", wraplength=245).pack(fill="x", pady=(0, 8))

    def _sync_runtime_status_visibility(self):
        status_text = self.runtime_status_message
        self.runtime_status_label.configure(text=status_text)
        if status_text and self.right_panel.winfo_manager():
            self.runtime_status_banner.pack_forget()
            if not self.runtime_status_label.winfo_manager():
                self.runtime_status_label.pack(fill="x", pady=(0, 12), before=self.session_apps_divider)
        elif status_text:
            self.runtime_status_label.pack_forget()
            self.runtime_status_banner.configure(text=status_text)
            if not self.runtime_status_banner.winfo_manager():
                self.runtime_status_banner.pack(fill="x", padx=26, pady=(12, 0), before=self.page_host)
        else:
            self.runtime_status_banner.pack_forget()
            self.runtime_status_label.pack_forget()

    def _resize_later_scroll_region(self, _event=None):
        self.later_canvas.configure(scrollregion=self.later_canvas.bbox("all"))
        content_height = self.later_rows_frame.winfo_reqheight()
        viewport_height = self.later_canvas.winfo_height()
        if content_height > viewport_height and not self.later_scrollbar.winfo_manager():
            self.later_scrollbar.pack(side="right", fill="y")
        elif content_height <= viewport_height and self.later_scrollbar.winfo_manager():
            self.later_scrollbar.pack_forget()

    def _resize_later_content(self, event):
        self.later_canvas.itemconfigure(self.later_canvas_window, width=event.width)

    def _start_focus_block(self):
        if not self.hero_finding or self.focus_end_at is not None:
            return
        try:
            duration = int(self.hero_finding.get("estimated_duration_minutes") or DEFAULT_DURATION_MINUTES)
        except (TypeError, ValueError):
            duration = DEFAULT_DURATION_MINUTES
        duration = min(180, max(1, duration))
        duration_seconds = duration * 60
        self.focus_finding_id = self.hero_finding["id"]
        self.focus_end_at = clock.monotonic() + duration_seconds
        notifier.mute_nonurgent_for(duration_seconds)
        self._tick_focus_block()

    def _tick_focus_block(self):
        if self.focus_end_at is None:
            return
        seconds_left = math.ceil(self.focus_end_at - clock.monotonic())
        if seconds_left <= 0:
            finding_id = self.focus_finding_id
            self.focus_end_at = None
            self.focus_finding_id = None
            self.focus_after_id = None
            if finding_id is not None:
                database.update_finding_state(finding_id, completed=True)
            self._refresh_data()
            return
        minutes, seconds = divmod(seconds_left, 60)
        self.focus_timer_label.configure(text=f"FOCUS BLOCK  {minutes:02d}:{seconds:02d} LEFT")
        self.start_focus_button.configure(state="disabled")
        self.not_now_button.configure(state="disabled")
        self.focus_after_id = self.root.after(1000, self._tick_focus_block)

    def _defer_hero(self):
        if self.hero_finding and self.focus_end_at is None:
            database.update_finding_state(self.hero_finding["id"], deferred=True)
            self._refresh_data()

    def _skip_finding(self, finding_id):
        database.update_finding_state(finding_id, dismissed=True)
        self._refresh_data()

    def _toggle_reason(self):
        self._reason_visible = not self._reason_visible
        self._render_hero()

    def select_session(self, _event=None):
        selected = self.sessions_tree.selection()
        if selected:
            self.selected_session_id = int(selected[0])
            self.findings_text.yview_moveto(0)
            self.refresh_findings()

    def on_filter_change(self, _event=None):
        self.all_findings_text.yview_moveto(0)
        self.refresh_findings()

    def refresh_findings(self, sessions=None):
        sessions = sessions if sessions is not None else self.sessions
        selected = next((item for item in sessions if item["id"] == self.selected_session_id), None)
        session_findings = selected["findings"] if selected else []
        self._write_findings(self.findings_text, session_findings)

        all_findings = [
            (session, finding)
            for session in sessions
            for finding in session["findings"]
        ]
        app_names = sorted({finding.get("app_name") or "Unknown app" for _, finding in all_findings})
        app_values = ("All apps", *app_names)
        self.app_filter_combo.configure(values=app_values)
        if self.app_filter.get() not in app_values:
            self.app_filter.set("All apps")

        selected_app = self.app_filter.get()
        selected_priority = self.priority_filter.get()
        selected_period = self.date_filter.get()
        priority_keys = {"Action needed": "action", "Review": "review", "For your information": "fyi"}
        now = datetime.now(timezone.utc).astimezone()
        if selected_period == "Today":
            period_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        elif selected_period == "Last 7 days":
            period_start = now - timedelta(days=7)
        else:
            period_start = None

        filtered = []
        for session, finding in all_findings:
            app_name = finding.get("app_name") or "Unknown app"
            priority = classify_priority(self._safe_score(finding, "importance"), self._safe_score(finding, "urgency"))
            if selected_app != "All apps" and app_name != selected_app:
                continue
            if selected_priority != "All priorities" and priority != priority_keys[selected_priority]:
                continue
            created_at = datetime.fromtimestamp(
                finding["created_at"], tz=timezone.utc
            ).astimezone()
            if period_start and created_at < period_start:
                continue
            filtered.append((session, finding))

        self.all_findings_count.configure(text=f"{len(filtered)} findings")
        self._write_findings(self.all_findings_text, filtered, include_session=True)

    def _write_findings(self, widget, findings, include_session=False):
        scroll_position = widget.yview()[0]
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        if not findings:
            widget.insert("end", "No findings to show.", "muted")
            widget.configure(state="disabled")
            widget.yview_moveto(scroll_position)
            return

        if include_session:
            rows = findings
            session_groups = defaultdict(list)
            for session, finding in rows:
                session_groups[session["id"]].append((session, finding))
            for session_id, items in session_groups.items():
                widget.insert("end", f"Session {session_id}\n", "app")
                self._write_finding_group(widget, [finding for _, finding in items])
        else:
            self._write_finding_group(widget, findings)
        widget.configure(state="disabled")
        widget.yview_moveto(scroll_position)

    def _write_finding_group(self, widget, findings):
        grouped = defaultdict(list)
        for finding in findings:
            grouped[finding.get("app_name") or "Unknown app"].append(finding)
        priority_labels = {"action": ("Action needed", "action"), "review": ("Review", "review"), "fyi": ("For your information", "fyi")}
        for app_name in sorted(grouped):
            app_findings = grouped[app_name]
            widget.insert("end", f"{app_name} ({len(app_findings)})\n", "app")
            by_priority = defaultdict(list)
            for finding in app_findings:
                priority = classify_priority(self._safe_score(finding, "importance"), self._safe_score(finding, "urgency"))
                by_priority[priority].append(finding)
            for priority in ("action", "review", "fyi"):
                if not by_priority[priority]:
                    continue
                label, tag = priority_labels[priority]
                widget.insert("end", f"  {label} ({len(by_priority[priority])})\n", tag)
                for finding in by_priority[priority]:
                    timestamp = datetime.fromtimestamp(
                        finding["created_at"], tz=timezone.utc
                    ).astimezone().strftime("%b %d %I:%M %p")
                    status = " [Skipped]" if finding.get("dismissed") else " [Completed]" if finding.get("completed") else " [Deferred]" if finding.get("deferred") else ""
                    widget.insert("end", f"    {timestamp}{status}  ", "timestamp")
                    widget.insert("end", str(finding.get("text") or "") + "\n\n")

def run_desktop_ui() -> None:
    """Start the Tk event loop for the desktop interface."""
    root = tk.Tk()
    FocusLensWindow(root)
    root.mainloop()
