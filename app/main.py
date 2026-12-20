# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from datetime import datetime
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from config import APP_VERSION, DATA_ROOT, PROJECT_ROOT, ensure_project_dirs
from pipeline import BookProcessor, CancelledError, ProcessOptions
from portable_runtime import engine_available
from visualizer import BookMapWindow
from review_window import ReviewWindow
from presentation_package import PRESENTATION_EXTENSIONS, PresentationProcessor
from material_collection import CollectionProcessor, COLLECTION_ROOT
from search_window import SearchWindow
from task_assistant import preferred_task, task_from_folder, save_diagnostic, resume_with_retry
from moon_ui import MotionButton, ReadingArt, Wallpaper, WallpaperSurface, load_preferences, save_preferences


class BookExtractorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        ensure_project_dirs()
        self.title(f"本地书籍解析器 v{APP_VERSION}")
        self.geometry("1180x820")
        self.minsize(900, 680)
        self.configure(bg="#0c1220")
        icon = PROJECT_ROOT / "app" / "book.ico"
        if icon.exists():
            self.iconbitmap(default=str(icon))
        self.events: queue.Queue = queue.Queue()
        self.processor: BookProcessor | None = None
        self.worker: threading.Thread | None = None
        self.latest_output: Path | None = None
        self._running = False
        self._started_at = None
        self._last_real_progress = None
        self._layout_timer = None
        self._responsive_labels = []
        self._appearance_path = PROJECT_ROOT / "data" / "ui_preferences.json"
        appearance = load_preferences(self._appearance_path)
        self.moon_theme_var = tk.BooleanVar(value=appearance["moon_theme"])
        self.background_var = tk.BooleanVar(value=appearance["background"])
        self.reduce_motion_var = tk.BooleanVar(value=appearance["reduce_motion"])
        self.protocol("WM_DELETE_WINDOW", self._request_close)
        self._make_style()
        self._make_ui()
        self._apply_appearance(persist=False)
        self.after(100, self._drain_events)
        self.after(1000, self._update_elapsed)

    def _make_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background="#0c1220")
        style.configure("Card.TFrame", background="#151f33")
        style.configure("TLabel", background="#0c1220", foreground="#e7edf8", font=("Microsoft YaHei UI", 10))
        style.configure("Card.TLabel", background="#151f33", foreground="#d9e4f5", font=("Microsoft YaHei UI", 10))
        style.configure("Title.TLabel", background="#0c1220", foreground="#ffffff", font=("Microsoft YaHei UI", 20, "bold"))
        style.configure("Metric.TLabel", background="#0c1220", foreground="#43d2a5", font=("Microsoft YaHei UI", 16, "bold"))
        style.configure("Subtitle.TLabel", background="#0c1220", foreground="#8fa6c8", font=("Microsoft YaHei UI", 10))
        style.configure("Accent.TButton", font=("Microsoft YaHei UI", 11, "bold"), padding=(18, 10), foreground="white", background="#3978f6")
        style.map("Accent.TButton", background=[("active", "#4b88ff"), ("disabled", "#3b4962")])
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(12, 8), background="#24334f", foreground="#eef4ff")
        style.map("TButton", background=[("active", "#304365")])
        style.map("TButton", foreground=[("disabled", "#8391a9")], background=[("disabled", "#1d293d"), ("active", "#304365")])
        style.configure("TButton", bordercolor="#33445f", lightcolor="#33445f", darkcolor="#33445f", borderwidth=1)
        style.configure("Accent.TButton", bordercolor="#3978f6", lightcolor="#3978f6", darkcolor="#3978f6")
        style.configure("Section.TLabel", background="#151f33", foreground="#f0f4fc", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("Muted.Card.TLabel", background="#151f33", foreground="#a3b3cc", font=("Microsoft YaHei UI", 9))
        style.configure("Danger.TButton", foreground="#ffb9b9", background="#412c38")
        style.configure("Side.TButton", padding=(10, 5))
        style.configure("TEntry", fieldbackground="#0e1728", foreground="#e7edf8", insertcolor="#ffffff", padding=7)
        style.configure("TCombobox", fieldbackground="#0e1728", foreground="#e7edf8", padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", "#0e1728")], foreground=[("readonly", "#e7edf8")])
        style.configure("TCheckbutton", background="#151f33", foreground="#d9e4f5", font=("Microsoft YaHei UI", 10))
        style.configure("TRadiobutton", background="#151f33", foreground="#d9e4f5", font=("Microsoft YaHei UI", 10))
        style.map("TRadiobutton", background=[("active", "#151f33")])
        style.map("TCheckbutton", background=[("active", "#151f33")])
        style.configure("Horizontal.TProgressbar", troughcolor="#202c43", background="#43d2a5", bordercolor="#202c43")
        style.configure("TNotebook", background="#0c1220", borderwidth=0, bordercolor="#24334f", lightcolor="#24334f", darkcolor="#24334f")
        style.configure("TNotebook.Tab", background="#24334f", foreground="#d9e4f5", padding=(18, 10), font=("Microsoft YaHei UI", 11))
        style.map("TNotebook.Tab", background=[("selected", "#3978f6"), ("active", "#304365")], foreground=[("selected", "white")])
        # Reversible palette layer; keep the native control states.
        palette = {"#0c1220": "#10182d", "#151f33": "#1a2540", "#0e1728": "#101b30",
                   "#3978f6": "#687de8", "#4b88ff": "#8295ff", "#24334f": "#2a3759",
                   "#304365": "#3b4e78", "#33445f": "#53628b", "#43d2a5": "#91a5ff",
                   "#8fa6c8": "#a5b4e0", "#202c43": "#283654"}
        if self.moon_theme_var.get():
            names = ["TFrame", "Card.TFrame", "TLabel", "Card.TLabel", "Title.TLabel", "Metric.TLabel",
                     "Subtitle.TLabel", "Accent.TButton", "TButton", "Section.TLabel", "Muted.Card.TLabel",
                     "Danger.TButton", "Side.TButton", "TEntry", "TCombobox", "TCheckbutton", "TRadiobutton",
                     "Horizontal.TProgressbar", "TNotebook", "TNotebook.Tab"]
            for name in names:
                values = style.configure(name) or {}
                style.configure(name, **{key: palette.get(value, value) if isinstance(value, str) else value for key, value in values.items()})
                for key, states in style.map(name).items():
                    style.map(name, **{key: [tuple(item[:-1]) + (palette.get(item[-1], item[-1]),) for item in states]})

    def _apply_appearance(self, persist=True):
        self._make_style()
        background = "#10182d" if self.moon_theme_var.get() else "#0c1220"
        self.configure(bg=background)
        self.settings_window.configure(bg=background)
        self.log.configure(bg="#101b30" if self.moon_theme_var.get() else "#0e1728")
        self.wallpaper.background = background
        self.wallpaper.enabled = self.background_var.get()
        if self.background_var.get():
            self.reading_art.grid()
        else:
            self.reading_art.grid_remove()
        self.wallpaper.invalidate()
        def refresh(widget):
            for child in widget.winfo_children():
                if isinstance(child, MotionButton):
                    child.refresh_palette()
                refresh(child)
        refresh(self)
        if persist:
            try:
                save_preferences(self._appearance_path, {"moon_theme": self.moon_theme_var.get(),
                    "background": self.background_var.get(), "reduce_motion": self.reduce_motion_var.get()})
            except OSError as error:
                self._append_log(f"外观已生效，但无法保存偏好：{error}")

    def _make_ui(self):
        self.wallpaper = Wallpaper(self, PROJECT_ROOT / "app" / "assets" / "moon-wallpaper-v2.png")
        self.wallpaper_layer = WallpaperSurface(self, self.wallpaper)
        self.wallpaper_layer.place(x=0, y=0, relwidth=1, relheight=1)
        self.tk.call("lower", str(self.wallpaper_layer))
        self.header = WallpaperSurface(self, self.wallpaper, height=82)
        self.header.pack(fill="x")
        self.header_title_shadow = self.header.create_text(138, 16, text="本地书籍解析器", anchor="nw", fill="#090f1e", font=("Microsoft YaHei UI", 20, "bold"))
        self.header_title = self.header.create_text(136, 14, text="本地书籍解析器", anchor="nw", fill="#ffffff", font=("Microsoft YaHei UI", 20, "bold"))
        self.header_subtitle_shadow = self.header.create_text(137, 53, text="导入资料 → 逐页核对 → 跨资料检索     ·     保留原件和元素编号", anchor="nw", fill="#090f1e", font=("Microsoft YaHei UI", 10, "bold"))
        self.header_subtitle = self.header.create_text(136, 52, text="导入资料 → 逐页核对 → 跨资料检索     ·     保留原件和元素编号", anchor="nw", fill="#d6e0ff", font=("Microsoft YaHei UI", 10, "bold"))
        self.body = body = WallpaperSurface(self, self.wallpaper)
        body.pack(fill="both", expand=True, padx=(136, 24), pady=(8, 20))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        sidebar = WallpaperSurface(body, self.wallpaper, width=250)
        sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        workspace = WallpaperSurface(body, self.wallpaper)
        workspace.grid(row=0, column=1, sticky="nsew")

        library = ttk.Frame(sidebar, style="Card.TFrame", padding=14)
        library.grid(row=0, column=0, sticky="ew")
        ttk.Label(library, text="我的资料", style="Section.TLabel").pack(anchor="w")
        self.library_count_var = tk.StringVar()
        ttk.Label(library, textvariable=self.library_count_var, style="Muted.Card.TLabel").pack(anchor="w", pady=(4, 12))
        self.library_var = tk.StringVar()
        self.library_box = ttk.Combobox(library, textvariable=self.library_var, state="readonly", width=22)
        self.library_box.pack(fill="x")
        self.library_box.bind("<<ComboboxSelected>>", self._library_selected)
        self.library_detail_var = tk.StringVar(value="选择资料后，可查看信息、复核或继续任务。")
        ttk.Label(library, textvariable=self.library_detail_var, wraplength=218, style="Muted.Card.TLabel").pack(fill="x", pady=10)
        self.refresh_button = MotionButton(library, text="刷新资料库", style="Side.TButton", command=self._refresh_library)
        self.refresh_button.pack(fill="x", pady=(0, 6))
        self.process_button = MotionButton(library, text="继续 / 补齐资料", style="Side.TButton", command=self._continue_or_prepare)
        self.process_button.pack(fill="x", pady=3)
        # Aliases preserve existing task-lock logic without duplicate visible actions.
        self.resume_button = self.package_button = self.process_button
        self.view_button = MotionButton(library, text="查看选中资料", command=lambda: self.workspace_tabs.select(self.browse_tab))
        self.view_button.pack(fill="x", pady=3)
        self.instructions = instructions = WallpaperSurface(sidebar, self.wallpaper, height=132)
        instructions.grid(row=1, column=0, sticky="ew", pady=12)
        self.instructions_text = instructions.create_text(104, 4, text="使用顺序\n1  导入资料\n2  检索与复核\n3  合并与追加\n\n先看原页\n再核对结果", anchor="nw", width=142, fill="#d4e0ff", font=("Microsoft YaHei UI", 9))
        sidebar.rowconfigure(2, weight=1)
        self.reading_art = WallpaperSurface(sidebar, self.wallpaper, height=160)
        self.reading_art.grid(row=2, column=0, sticky="nsew")
        self.bind("<Configure>", self._fit_wallpaper_layout, add=True)

        self.workspace_tabs = ttk.Notebook(workspace)
        self.workspace_tabs.pack(fill="x", pady=(0, 12))
        self.import_tab = ttk.Frame(self.workspace_tabs)
        self.browse_tab = ttk.Frame(self.workspace_tabs)
        self.merge_tab = ttk.Frame(self.workspace_tabs)
        for tab, title in [(self.import_tab, "1  导入与处理"), (self.browse_tab, "2  查看与检索"), (self.merge_tab, "3  合并与追加")]:
            self.workspace_tabs.add(tab, text=title)
        self.workspace_tabs.bind("<<NotebookTabChanged>>", self._fit_workspace)

        card = ttk.Frame(self.import_tab, style="Card.TFrame", padding=12)
        card.pack(fill="x")
        card.columnconfigure(0, weight=1)
        ttk.Label(card, text="导入与解析", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(card, text="默认提取 PDF 文字层。扫描件请在设置中启用 OCR。", style="Muted.Card.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(5, 8))
        self.pdf_var = tk.StringVar()
        self.input_entry = ttk.Entry(card, textvariable=self.pdf_var)
        self.input_entry.grid(row=2, column=0, sticky="ew")
        self.choose_button = MotionButton(card, text="选择 PDF / PPT", command=self._choose_pdf)
        self.choose_button.grid(row=2, column=1, padx=(10, 0))
        self.settings_window = tk.Toplevel(self)
        self.settings_window.title("解析设置 · 本地输出、识别与外观")
        self.settings_window.geometry("640x340")
        self.settings_window.resizable(False, False)
        self.settings_window.configure(bg="#0c1220")
        self.settings_window.transient(self)
        self.settings_window.protocol("WM_DELETE_WINDOW", self.settings_window.withdraw)
        self.settings_window.withdraw()
        settings_card = ttk.Frame(self.settings_window, style="Card.TFrame", padding=16)
        settings_card.pack(fill="both", expand=True)
        settings_card.columnconfigure(0, weight=1)
        ttk.Label(settings_card, text="输出位置（不修改已有资料）", style="Muted.Card.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.output_var = tk.StringVar(value=str(DATA_ROOT))
        self.output_entry = ttk.Entry(settings_card, textvariable=self.output_var)
        self.output_entry.grid(row=1, column=0, sticky="ew")
        self.output_button = MotionButton(settings_card, text="更改目录", command=self._choose_output)
        self.output_button.grid(row=1, column=1, padx=(10, 0))
        self.mineru_var = tk.BooleanVar(value=False)
        self.tables_var = tk.BooleanVar(value=True)
        self.offline_var = tk.BooleanVar(value=True)
        self.paddle_var = tk.BooleanVar(value=False)
        self.settings_button = MotionButton(card, text="解析与外观设置", command=self._toggle_settings)
        self.settings_button.grid(row=7, column=1, sticky="e", padx=(10, 0), pady=(14, 0))
        self.settings_frame = ttk.Frame(settings_card, style="Card.TFrame")
        self.settings_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        self.option_buttons = []
        for row, (text, variable) in enumerate([
            ("启用 OCR（MinerU）", self.mineru_var),
            ("提取表格 CSV 与原图", self.tables_var),
            ("禁止下载模型（默认）", self.offline_var),
            ("失败时启用备用识别（PaddleOCR）", self.paddle_var),
        ]):
            button = ttk.Checkbutton(self.settings_frame, text=text, variable=variable)
            button.grid(row=row // 2, column=row % 2, sticky="w", padx=(0, 16), pady=3)
            self.option_buttons.append(button)
        appearance = ttk.Frame(settings_card, style="Card.TFrame")
        appearance.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        ttk.Label(appearance, text="界面外观", style="Muted.Card.TLabel").pack(anchor="w", pady=(0, 6))
        for text, variable in [("月夜蓝紫主题", self.moon_theme_var), ("全窗口月夜背景", self.background_var), ("减少动效", self.reduce_motion_var)]:
            ttk.Checkbutton(appearance, text=text, variable=variable, command=self._apply_appearance).pack(side="left", padx=(0, 16))
        MotionButton(settings_card, text="完成", command=self.settings_window.withdraw).grid(row=4, column=1, sticky="e", pady=(16, 0))
        action = ttk.Frame(card, style="Card.TFrame")
        action.grid(row=7, column=0, sticky="ew", pady=(14, 0))
        self.start_button = MotionButton(action, text="开始解析资料", style="Accent.TButton", command=self._start)
        self.start_button.pack(side="left")

        browse = ttk.Frame(self.browse_tab, style="Card.TFrame", padding=16)
        browse.pack(fill="both", expand=True)
        ttk.Label(browse, text="查看、检索与核对", style="Section.TLabel").pack(anchor="w")
        label = ttk.Label(browse, text="全文检索可跨教材和课件。离线阅读器可打开 TXT 或资料包中的 elements.jsonl，逐段摘选分享。", style="Muted.Card.TLabel", wraplength=620)
        label.pack(anchor="w", pady=(8, 14))
        self._responsive_labels.append(label)
        reading = ttk.Frame(browse, style="Card.TFrame")
        reading.pack(anchor="w")
        self.search_button = MotionButton(reading, text="全文与高级搜索", style="Accent.TButton", command=self._search_materials)
        self.search_button.pack(side="left")
        self.reader_button = MotionButton(reading, text="打开离线阅读器", command=self._open_reader)
        self.reader_button.pack(side="left", padx=(8, 0))
        inspect = ttk.Frame(browse, style="Card.TFrame")
        inspect.pack(fill="x", pady=12)
        self.review_button = MotionButton(inspect, text="文字复核 / 章节", command=self._review_book)
        self.review_button.pack(side="left", padx=(0, 8))
        self.visualize_button = MotionButton(inspect, text="书籍内容地图", command=self._visualize_book)
        self.visualize_button.pack(side="left")
        self.open_button = MotionButton(inspect, text="打开资料目录", command=self._open_output, state="disabled")
        self.open_button.pack(side="left", padx=(8, 0))
        label = ttk.Label(browse, text="直接命中与关联候选需区分；文件完整不代表 OCR 或知识点零遗漏。", style="Muted.Card.TLabel", wraplength=620)
        label.pack(anchor="w", pady=12)
        self._responsive_labels.append(label)

        merge = ttk.Frame(self.merge_tab, style="Card.TFrame", padding=16)
        merge.pack(fill="both", expand=True)
        ttk.Label(merge, text="把教材和课件整理到一起", style="Section.TLabel").pack(anchor="w")
        label = ttk.Label(merge, text="来源独立编号，原包不修改。语义重叠交给 AI 判断，不自动删除内容。", style="Muted.Card.TLabel", wraplength=620)
        label.pack(anchor="w", pady=(8, 14))
        self._responsive_labels.append(label)
        self.merge_mode_var = tk.StringVar(value="create")
        self.merge_options = []
        for text, mode in [("新建集合：合并已有资料包与新文件", "create"), ("追加资料：给已有书籍或集合补充新资料", "append")]:
            radio = ttk.Radiobutton(merge, text=text, value=mode, variable=self.merge_mode_var)
            radio.pack(anchor="w", pady=6)
            self.merge_options.append(radio)
        self.collection_button = self.append_button = MotionButton(merge, text="选择资料并继续", style="Accent.TButton", command=self._manage_collection)
        self.collection_button.pack(anchor="w", pady=14)
        label = ttk.Label(merge, text="先在左侧选原书或集合，再追加新PDF/PPT；单本书会经确认建立集合，原资料包不变。", style="Muted.Card.TLabel", wraplength=620)
        label.pack(anchor="w")
        self._responsive_labels.append(label)

        progress_frame = ttk.Frame(workspace, style="Card.TFrame", padding=12)
        progress_frame.pack(fill="x", pady=12)
        self.status_var = tk.StringVar(value="就绪，等待导入资料")
        status_row = ttk.Frame(progress_frame, style="Card.TFrame")
        status_row.pack(fill="x", pady=(0, 7))
        ttk.Label(status_row, text="任务进度", style="Section.TLabel").pack(side="left")
        self.elapsed_var = tk.StringVar(value="尚未开始")
        ttk.Label(status_row, textvariable=self.elapsed_var, style="Muted.Card.TLabel").pack(side="left", padx=16)
        self.percent_var = tk.StringVar(value="0%")
        self.cancel_button = MotionButton(status_row, text="安全停止", style="Danger.TButton", command=self._cancel, state="disabled")
        self.cancel_button.pack(side="right", padx=(12, 0))
        ttk.Label(status_row, textvariable=self.percent_var, style="Section.TLabel").pack(side="right")
        self.progress = ttk.Progressbar(progress_frame, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.status_label = ttk.Label(progress_frame, textvariable=self.status_var, style="Card.TLabel", wraplength=620)
        self.status_label.pack(fill="x", pady=(10, 0))
        self.activity_var = tk.StringVar(value="等待任务")
        self.activity_label = ttk.Label(progress_frame, textvariable=self.activity_var, style="Muted.Card.TLabel", wraplength=620)
        self.activity_label.pack(fill="x", pady=(6, 0))
        progress_frame.bind("<Configure>", lambda e: [label.configure(wraplength=max(220, e.width-36)) for label in (self.status_label, self.activity_label)])

        log_frame = ttk.Frame(workspace, style="Card.TFrame", padding=12)
        log_frame.pack(fill="both", expand=True)
        log_header = ttk.Frame(log_frame, style="Card.TFrame")
        log_header.pack(fill="x", pady=(0, 8))
        ttk.Label(log_header, text="处理记录", style="Section.TLabel").pack(side="left")
        self.follow_log_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(log_header, text="跟随最新记录", variable=self.follow_log_var).pack(side="right")
        log_body = ttk.Frame(log_frame, style="Card.TFrame")
        log_body.pack(fill="both", expand=True)
        self.log = tk.Text(log_body, height=5, bg="#0e1728", fg="#becde2", insertbackground="white", relief="flat", font=("Microsoft YaHei UI", 9), padx=12, pady=10, wrap="word", state="disabled")
        scrollbar = ttk.Scrollbar(log_body, command=self.log.yview)
        scrollbar.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("warning", foreground="#efc27f")
        self.log.tag_configure("error", foreground="#ffabab")
        self.log.tag_configure("time", foreground="#7e91ad")
        self._refresh_library()
        self._append_log("默认结果保存在 data 文件夹，含原件副本和页面图像。请勿直接公开资料包或诊断日志。")

    def _fit_workspace(self, _event=None):
        # Notebook otherwise reserves the tallest hidden page, crowding the always-visible log.
        self.update_idletasks()
        selected = self.workspace_tabs.select()
        if selected:
            page = self.nametowidget(selected)
            self.workspace_tabs.configure(height=page.winfo_reqheight())

    def _fit_wallpaper_layout(self, event):
        if event.widget is not self:
            return
        # Keep the large moon-window gutter at normal size; reclaim room for
        # real controls at the existing minimum width instead of clipping them.
        gutter = max(24, min(136, 24 + round((event.width - 1000) * 112 / 180)))
        self.body.pack_configure(padx=(gutter, 24))
        self.header.coords(self.header_title, gutter, 14)
        self.header.coords(self.header_title_shadow, gutter+2, 16)
        self.header.coords(self.header_subtitle, gutter, 52)
        self.header.coords(self.header_subtitle_shadow, gutter+1, 53)
        for item in (self.header_subtitle, self.header_subtitle_shadow):
            self.header.itemconfigure(item, width=max(240, event.width-gutter-24))
        # The workflow is already named in tabs. Hide the redundant help text
        # when its narrow-window position would obscure the companion's face.
        self.instructions.itemconfigure(self.instructions_text, state="normal" if event.width >= 1100 else "hidden")
        self.wallpaper.invalidate()
        if self._layout_timer is None:
            self._layout_timer = self.after_idle(self._adapt_workspace)

    def _adapt_workspace(self):
        self._layout_timer = None
        for label in self._responsive_labels:
            width = max(240, label.master.winfo_width()-32)
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)
            # Short windows keep real actions and the log, not redundant help.
            if self.winfo_height() < 780 and label.winfo_manager() == "pack":
                siblings = label.master.pack_slaves()
                index = siblings.index(label)
                label._restore_pack = (label.pack_info(), siblings[index+1] if index+1 < len(siblings) else None)
                label.pack_forget()
            elif self.winfo_height() >= 780 and not label.winfo_manager() and hasattr(label, "_restore_pack"):
                options, following = label._restore_pack
                label.pack(**options, **({"before": following} if following is not None else {}))
        self._fit_workspace()

    def _toggle_settings(self):
        if self.settings_window.winfo_viewable():
            self.settings_window.withdraw()
        else:
            self.settings_window.geometry(f"640x340+{max(0, self.winfo_x()+(self.winfo_width()-640)//2)}+{max(0, self.winfo_y()+(self.winfo_height()-340)//2)}")
            self.settings_window.deiconify()
            self.settings_window.lift()

    def _update_elapsed(self):
        if self._running and self._started_at is not None:
            seconds = int(time.monotonic() - self._started_at)
            self.elapsed_var.set(f"已用时 {seconds // 60:02d}:{seconds % 60:02d}")
            if self._last_real_progress is not None and time.monotonic() - self._last_real_progress >= 600:
                self.activity_var.set("10分钟未收到新阶段进展，不代表已卡死。可继续等待或安全停止，勿重复启动同一任务。")
        self.after(1000, self._update_elapsed)

    def _choose_pdf(self):
        value = filedialog.askopenfilename(title="选择PDF或PowerPoint课件", filetypes=self._material_types())
        if value:
            self.pdf_var.set(value)
            kind = "PPT课件" if Path(value).suffix.lower() in PRESENTATION_EXTENSIONS else "PDF教材"
            self.status_var.set(f"已识别为{kind}，点击开始即可；处理完成会自动生成资料包。")

    def _open_reader(self):
        # Open only the built-in local template. The user picks what to load.
        try:
            os.startfile(str(PROJECT_ROOT / "Reader.html"))
        except OSError:
            messagebox.showerror("阅读器未打开", "请用浏览器打开项目目录中的 Reader.html，再选择 TXT 或 elements.jsonl。")

    def _search_materials(self):
        self._refresh_library()
        manifests = list(self._library_paths.values())
        if not manifests:
            messagebox.showinfo("暂无可检索资料", "请先解析资料并生成AI资料包，或将输出位置指向已有任务目录。")
            return
        SearchWindow(self, manifests)

    @staticmethod
    def _material_types():
        return [("PDF和PowerPoint资料", "*.pdf *.ppt *.pptx *.pps *.ppsx *.pot *.potx *.pptm *.ppsm *.potm"),
                ("PDF", "*.pdf"), ("PowerPoint", "*.ppt *.pptx *.pps *.ppsx *.pot *.potx *.pptm *.ppsm *.potm")]

    def _create_collection(self):
        base = filedialog.askdirectory(title="选择已有AI资料包或书籍任务目录（取消则只添加新资料）", initialdir=self.output_var.get())
        files = filedialog.askopenfilenames(title="选择要加入集合的PPT/PDF（可多选；已有包可不选）", filetypes=self._material_types())
        if not base and not files:
            return
        self._set_running()
        self.processor = self._collection_processor()
        self.worker = threading.Thread(target=self._run_collection_worker, args=("create", base, files, self.offline_var.get()), daemon=True)
        self.worker.start()

    def _manage_collection(self):
        if self._running:
            return
        if self.merge_mode_var.get() == "append":
            self._append_collection()
        else:
            self._create_collection()

    def _append_collection(self):
        selected = self._selected_manifest()
        root = None
        base = None
        if selected:
            try:
                if json.loads(selected.read_text(encoding="utf-8")).get("kind") == "material_collection":
                    root = str(selected.parent)
                elif (selected.parent / "ai_package" / "index.json").is_file():
                    root = str(selected.parent)
            except (OSError, ValueError):
                pass
        root = root or filedialog.askdirectory(title="选择原书任务文件夹、AI资料包或资料集合（不是新PDF所在目录）", initialdir=self.output_var.get())
        if not root:
            return
        if not (Path(root)/"package.json").is_file():
            if (Path(root)/"ai_package/index.json").is_file() or (Path(root)/"index.json").is_file():
                base = root
            else:
                messagebox.showerror("尚未找到可追加的资料包", "请选择原书的任务文件夹或ai_package文件夹，不是Downloads。若原任务尚未完成，请先继续原任务生成资料包；也可以选择“新建集合”只导入新文件。")
                return
        files = filedialog.askopenfilenames(title="选择后期追加的PPT/PDF，或已生成资料包的index.json（可多选）", filetypes=
            [("可追加资料", "*.pdf *.ppt *.pptx *.pps *.ppsx *.pot *.potx *.pptm *.ppsm *.potm index.json"),
             ("已有AI资料包索引", "index.json")] + self._material_types(), initialdir=str(Path.home()/"Downloads"))
        if not files:
            return
        if base and not messagebox.askyesno("将原书和新资料放入集合", "当前目标是单本书的资料包。将新建资料集合，复制原资料包并加入新文件，会额外占用磁盘空间；原资料包不修改，已有编号保留。\n\n原资料：" + str(base) + f"\n新文件：{len(files)}份\n\n是否继续？"):
            return
        self._set_running()
        self.processor = self._collection_processor()
        mode = "create" if base else "append"
        self.worker = threading.Thread(target=self._run_collection_worker, args=(mode, base or root, files, self.offline_var.get()), daemon=True)
        self.worker.start()

    def _collection_processor(self):
        processor = CollectionProcessor(lambda msg, value: self.events.put(("progress", msg, value)))
        processor.run_mineru = self.mineru_var.get()
        processor.paddle_fallback = self.paddle_var.get()
        processor.extract_tables = self.tables_var.get()
        return processor

    def _run_collection_worker(self, mode, base, files, offline_only=True):
        try:
            self.processor.offline_only = offline_only
            if mode == "create":
                root = self.processor.create(base or None, files)
            elif mode == "append":
                root = self.processor.append(Path(base)/"manifest.json", files)
            else:
                root = self.processor.resume(Path(base))
            self.events.put(("collection_done", root))
        except CancelledError as exc:
            self.events.put(("cancelled", str(exc)))
        except Exception as exc:
            self._worker_error(exc)

    def _refresh_library(self):
        self._library_paths = {}
        root = Path(self.output_var.get())
        paths = set(root.glob("*/manifest.json")) | set(COLLECTION_ROOT.glob("*/manifest.json"))
        for path in sorted(paths):
            try:
                manifest = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(manifest, dict):
                    continue
                status = self._status_text(manifest)
                label = f"{'[集合] ' if manifest.get('kind') == 'material_collection' else ''}{path.parent.name} · {status}"
                self._library_paths[label] = path
            except (OSError, ValueError):
                continue
        self.library_box["values"] = ["手动选择其他任务…"] + list(self._library_paths)
        if self.library_var.get() not in self._library_paths:
            suggested = preferred_task(self._library_paths.values())
            label = next((label for label, path in self._library_paths.items() if path == suggested), "手动选择其他任务…")
            self.library_var.set(label)
        self.library_count_var.set(f"{len(self._library_paths)} 份资料 / 集合 · 可选择其他目录")
        self._library_selected()

    @staticmethod
    def _status_text(manifest):
        status = manifest.get("status", "unknown")
        names = {"completed": "已完成", "completed_with_warnings": "完成 / 有警告",
                 "cancelled": "已中断", "failed": "失败 / 可续跑", "running": "处理中",
                 "processing": "处理中 / 可检查续跑",
                 "pending": "待处理", "unknown": "状态未知"}
        # 失败/中断比复核警告更重要，避免把未完成任务显示为仅待复核。
        if manifest.get("review_required") and status in {"completed", "completed_with_warnings"}:
            return "完成 / 待复核"
        return names.get(status, str(status))

    def _library_selected(self, event=None):
        selected = self._selected_manifest()
        if not selected:
            self.library_detail_var.set("选择资料后，可复核、生成资料包或继续中断任务。\n不在列表中？操作时可手动选择。")
        else:
            try:
                manifest = json.loads(selected.read_text(encoding="utf-8"))
                kind = {"presentation": "PPT 课件", "material_collection": "资料集合"}.get(manifest.get("kind"), "PDF 教材")
                name = selected.parent.name
                display_name = name if len(name) <= 30 else name[:29] + "…"
                self.library_detail_var.set(f"{display_name}\n\n{kind} · {self._status_text(manifest)}\n原件与编号保留，提取结果需复核。")
            except (OSError, ValueError, TypeError):
                self.library_detail_var.set("清单暂时无法读取，请刷新资料库。")
        if not self._running:
            self.open_button.configure(state="normal" if selected or self.latest_output else "disabled")
            try:
                manifest = json.loads(selected.read_text(encoding="utf-8")) if selected else None
                action = self._existing_action(manifest, selected)
                text = {"resume": "继续中断任务", "package": "补齐 AI 资料包", "view": "资料已就绪 · 查看", "choose": "选择任务并继续"}[action]
                self.process_button.configure(text=text, state="normal")
            except (OSError, ValueError, TypeError):
                self.process_button.configure(text="清单异常 · 请刷新", state="disabled")

    @staticmethod
    def _existing_action(manifest, path=None):
        if manifest is None:
            return "choose"
        if manifest.get("status") not in {"completed", "completed_with_warnings"}:
            return "resume"
        if manifest.get("kind") == "material_collection":
            return "view" if path and (path.parent / "package.json").is_file() else "resume"
        if manifest.get("ai_package", {}).get("status") == "completed" and path and (path.parent / "ai_package" / "index.json").is_file():
            return "view"
        return "package"

    def _continue_or_prepare(self):
        if self._running:
            return
        selected = self._selected_manifest()
        if not selected:
            selected = self._choose_task_folder()
            if not selected:
                return
            self.output_var.set(str(selected.parent.parent))
            self._refresh_library()
            label = next((label for label, path in self._library_paths.items() if path == selected), None)
            if label is None:
                messagebox.showerror("无法继续", "任务清单无法载入，请检查文件内容。")
                return
            self.library_var.set(label)
            self._library_selected()
        try:
            action = self._existing_action(json.loads(selected.read_text(encoding="utf-8")), selected)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("无法继续", str(exc))
            return
        if action == "resume":
            self._resume()
        elif action == "package":
            self._prepare_ai_package()
        else:
            self.workspace_tabs.select(self.browse_tab)
            self.status_var.set("资料已完成，无需重新处理；可检索、复核或打开目录。")

    def _selected_manifest(self):
        return self._library_paths.get(self.library_var.get())

    def _choose_task_folder(self):
        value = filedialog.askdirectory(title="选择那本书或课件的任务文件夹（不用找JSON文件）", initialdir=self.output_var.get())
        if not value:
            return None
        try:
            return task_from_folder(value)
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror("没有找到可继续的任务", str(error))
            return None

    def _worker_error(self, error):
        self.events.put(("error", save_diagnostic(error, PROJECT_ROOT / "logs")))

    def _choose_output(self):
        value = filedialog.askdirectory(title="选择输出目录", initialdir=self.output_var.get())
        if value:
            self.output_var.set(value)
            self._refresh_library()

    def _start(self):
        pdf = Path(self.pdf_var.get().strip())
        output = Path(self.output_var.get().strip())
        if not pdf.is_file() or pdf.suffix.lower() not in PRESENTATION_EXTENSIONS | {".pdf"}:
            messagebox.showerror("无法开始", "请先选择有效的 PDF 或 PowerPoint 文件。")
            return
        if pdf.suffix.lower() == ".pdf" and self.mineru_var.get():
            if not engine_available("mineruenv") and not (self.paddle_var.get() and engine_available("paddleenv")):
                messagebox.showerror("请先安装识别引擎", "请关闭程序，在项目目录运行 py -3.12 install.py --mineru。只读文字层可取消勾选 OCR。")
                return
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._worker_error(error)
            return
        self._set_running()
        processor_type = PresentationProcessor if pdf.suffix.lower() in PRESENTATION_EXTENSIONS else BookProcessor
        self.processor = processor_type(lambda msg, value: self.events.put(("progress", msg, value)))
        options = ProcessOptions(
            extract_tables=self.tables_var.get(),
            run_mineru=self.mineru_var.get(),
            native_package=not self.mineru_var.get(),
            paddle_fallback=self.paddle_var.get(),
            offline_only=self.offline_var.get(),
        )
        self._append_log(f"开始处理：{pdf}")
        self.worker = threading.Thread(target=self._run_worker, args=(pdf, output, options), daemon=True)
        self.worker.start()

    def _resume(self):
        value = self._selected_manifest() or self._choose_task_folder()
        if not value:
            return
        manifest_path = Path(value)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.name.lower() != "manifest.json":
                raise ValueError("请选择任务目录中的 manifest.json")
            if manifest.get("kind") == "material_collection":
                self._set_running()
                self.processor = self._collection_processor()
                self.worker = threading.Thread(target=self._run_collection_worker, args=("resume", str(manifest_path), (), self.offline_var.get()), daemon=True)
                self.worker.start()
                return
            if manifest.get("status") == "completed" and manifest.get("ai_package", {}).get("status") not in {"cancelled", "failed"}:
                messagebox.showinfo("无需继续", "该任务已经完整完成。")
                return
            settings = manifest.get("settings") or {}
            self.tables_var.set(bool(settings.get("extract_tables", True)))
            self.mineru_var.set(bool(settings.get("run_mineru", True)))
            self.paddle_var.set(bool(settings.get("paddle_fallback", True)))
            source_path = manifest_path.parent / manifest["source"]["archived_path"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            messagebox.showerror("无法继续", f"任务清单无效：{exc}")
            return

        self.pdf_var.set(str(source_path))
        self.output_var.set(str(manifest_path.parent.parent))
        self.latest_output = manifest_path.parent
        self._set_running()
        if manifest.get("kind") == "presentation":
            self.processor = PresentationProcessor(lambda msg, value: self.events.put(("progress", msg, value)))
        self.processor.resume_offline_only = self.offline_var.get()
        self._append_log(f"继续中断任务：{manifest_path.parent}")
        self.worker = threading.Thread(target=self._run_resume_worker, args=(manifest_path,), daemon=True)
        self.worker.start()

    def _set_running(self):
        self._running = True
        self._started_at = time.monotonic()
        self._last_real_progress = self._started_at
        self.elapsed_var.set("已用时 00:00")
        self.status_var.set("正在准备任务……")
        for widget in [self.input_entry, self.output_entry, self.choose_button,
                       self.output_button, self.refresh_button, self.settings_button, self.search_button, self.reader_button, *self.option_buttons, *self.merge_options]:
            widget.configure(state="disabled")
        self.library_box.configure(state="disabled")
        self.start_button.configure(state="disabled")
        self.resume_button.configure(state="disabled")
        self.package_button.configure(state="disabled")
        self.visualize_button.configure(state="disabled")
        self.review_button.configure(state="disabled")
        self.collection_button.configure(state="disabled")
        self.append_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self.progress["value"] = 0
        self.percent_var.set("0%")
        self.activity_var.set("正在准备任务……")
        self.processor = BookProcessor(lambda msg, value: self.events.put(("progress", msg, value)))

    def _visualize_book(self):
        value = self._selected_manifest() or self._choose_task_folder()
        if not value:
            return
        try:
            if json.loads(Path(value).read_text(encoding="utf-8")).get("kind") in {"presentation", "material_collection"}:
                messagebox.showinfo("课件与集合预览", "请用“打开结果目录”查看课件的source/pages整页预览及资料集合目录；书籍地图目前仅用于PDF任务。")
                return
            BookMapWindow(self, Path(value))
        except Exception as exc:
            messagebox.showerror("无法显示书籍地图", f"{type(exc).__name__}: {exc}")

    def _review_book(self):
        value = self._selected_manifest() or self._choose_task_folder()
        if value:
            try:
                if json.loads(Path(value).read_text(encoding="utf-8")).get("kind") in {"presentation", "material_collection"}:
                    messagebox.showinfo("复核入口", "书籍复核窗口目前仅用于PDF。课件可从资料包的pages和source/pages逐页查看。")
                    return
                ReviewWindow(self, Path(value))
            except Exception as exc:
                messagebox.showerror("无法打开复核", str(exc))

    def _prepare_ai_package(self):
        value = self._selected_manifest() or self._choose_task_folder()
        if not value:
            return
        manifest_path = Path(value)
        if manifest_path.name.lower() != "manifest.json":
            messagebox.showerror("无法生成", "请选择任务目录中的 manifest.json。")
            return
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("任务记录不是有效的对象")
        except (OSError, ValueError) as error:
            self._worker_error(error)
            return
        if manifest.get("kind") == "material_collection":
            messagebox.showinfo("资料集合", "集合已通过package.json指向最新版。要加入新内容，请用“向已有集合追加资料”。")
            return
        self.latest_output = manifest_path.parent
        self._set_running()
        self._append_log(f"开始生成本地资料包：{manifest_path.parent}")
        self.processor.resume_offline_only = self.offline_var.get()
        self.worker = threading.Thread(target=self._run_package_worker, args=(manifest_path,), daemon=True)
        self.worker.start()

    def _run_worker(self, pdf: Path, output: Path, options: ProcessOptions):
        try:
            result = self.processor.process(pdf, output, options)
            self.events.put(("done", result))
        except CancelledError as exc:
            self.events.put(("cancelled", str(exc)))
        except Exception as exc:
            self._worker_error(exc)

    def _run_resume_worker(self, manifest_path: Path):
        try:
            result = resume_with_retry(self.processor, manifest_path, lambda msg, value: self.events.put(("progress", msg, value)))
            self.events.put(("done", result))
        except CancelledError as exc:
            self.events.put(("cancelled", str(exc)))
        except Exception as exc:
            self._worker_error(exc)

    def _run_package_worker(self, manifest_path: Path):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest.get("kind") == "presentation":
                self.processor = PresentationProcessor(lambda msg, value: self.events.put(("progress", msg, value)))
                result = self.processor.resume(manifest_path)
                self.events.put(("package_done", result))
                return
            result = self.processor.prepare_ai_package(manifest_path)
            self.events.put(("package_done", result))
        except CancelledError as exc:
            self.events.put(("cancelled", str(exc)))
        except Exception as exc:
            self._worker_error(exc)

    def _cancel(self):
        if self.processor:
            self.processor.cancel()
            self.status_var.set("正在安全取消，已完成页面会保留……")

    def _request_close(self):
        review_workers = [window for window in self.winfo_children() if isinstance(window, ReviewWindow)
                          and window.worker and window.worker.is_alive()]
        if (self.worker and self.worker.is_alive()) or review_workers:
            if not messagebox.askyesno("安全退出", "任务正在运行。取消任务并保存已有结果后退出？"):
                return
            self._cancel()
            for window in review_workers:
                window._cancel_rerun()
            self.after(200, self._wait_for_close)
        else:
            self.destroy()

    def destroy(self):
        if self._layout_timer is not None:
            self.after_cancel(self._layout_timer)
            self._layout_timer = None
        if hasattr(self, "wallpaper"):
            self.wallpaper.dispose()
        # Child-owned after callbacks must be cancelled by their owner before the
        # root sweeps remaining timers; otherwise Tcl commands can be deleted twice.
        def stop_visual_timers(widget):
            for child in widget.winfo_children():
                if isinstance(child, MotionButton):
                    child._cancel_timer()
                elif isinstance(child, ReadingArt):
                    child._dispose(None)
                stop_visual_timers(child)
        stop_visual_timers(self)
        # 关闭整应用时取消 Tcl 定时任务，防止再次创建窗口时触发已销毁回调。
        for timer in self.tk.splitlist(self.tk.call("after", "info")):
            self.after_cancel(timer)
        super().destroy()

    def _wait_for_close(self):
        review_busy = any(isinstance(window, ReviewWindow) and window.worker and window.worker.is_alive()
                          for window in self.winfo_children())
        if (self.worker and self.worker.is_alive()) or review_busy:
            self.after(200, self._wait_for_close)
        else:
            self.destroy()

    def _open_output(self):
        selected = self._selected_manifest()
        target = selected.parent if selected else self.latest_output
        if target and target.exists():
            os.startfile(target)

    def _drain_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    _, message, value = event
                    if "进程存活" not in message:
                        self._last_real_progress = time.monotonic()
                    self.status_var.set(message)
                    self.progress["value"] = value * 100
                    self.percent_var.set(f"{value * 100:.0f}%")
                    parts = [part.strip() for part in message.split("｜") if part.strip()]
                    self.activity_var.set("  ·  ".join(parts[1:]) if len(parts) > 1 else parts[0])
                    self._append_log(message)
                elif event[0] == "done":
                    result = event[1]
                    self.latest_output = result.output_dir
                    self._finish_controls()
                    self.open_button.configure(state="normal")
                    self.status_var.set(f"完成：共处理 {result.page_count} 页")
                    self.percent_var.set("100%")
                    self.progress["value"] = 100
                    self.activity_var.set("存在警告或未完成阶段，请查看质量报告" if result.status == "completed_with_warnings" else "全部阶段已完成")
                    self._append_log(f"结果目录：{result.output_dir}")
                    messagebox.showinfo("处理完成", f"{'结果已保存，请查看格式限制与复核警告。' if result.status == 'completed_with_warnings' else '资料已处理完成。'}\n\n结果位置：\n{result.output_dir}")
                elif event[0] == "cancelled":
                    self._finish_controls()
                    self.status_var.set(event[1])
                    self.activity_var.set("任务已安全停止，可稍后继续")
                    self._append_log(event[1])
                elif event[0] == "collection_done":
                    self.latest_output = Path(event[1])
                    self._finish_controls()
                    self.open_button.configure(state="normal")
                    self.status_var.set("资料集合已更新，旧编号及历史版本保留")
                    self.progress["value"] = 100
                    self.percent_var.set("100%")
                    self.activity_var.set("从package.json读取最新目录；由AI处理重叠和知识整理")
                    self._append_log(f"资料集合：{self.latest_output}")
                    messagebox.showinfo("资料集合完成", f"资料已集中保存，原书籍资料包未修改。\n\n{self.latest_output}")
                elif event[0] == "package_done":
                    result = event[1]
                    self.latest_output = result.output_dir / "ai_package"
                    self._finish_controls()
                    self.open_button.configure(state="normal")
                    self.status_var.set("AI 资料包生成完成")
                    self.percent_var.set("100%")
                    self.progress["value"] = 100
                    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
                    needs_review = manifest.get("review_required", False)
                    self.activity_var.set("文件完整性已通过，但模型警告仍需复核" if needs_review else "逐元素资料包已完成；OCR准确性仍需抽查")
                    self._append_log(f"AI 资料包：{self.latest_output}")
                    messagebox.showinfo("资料包完成", f"逐元素资料包已生成。{'存在模型警告，请查看 review_issues.json。' if needs_review else ''}\n\n位置：\n{self.latest_output}")
                elif event[0] == "error":
                    self._finish_controls()
                    record = event[1]
                    if isinstance(record, dict):
                        self.status_var.set(record["title"])
                        self.activity_var.set(record["advice"])
                        self._append_log(record["technical"])
                        diagnostic = record.get("path")
                        if diagnostic:
                            self._append_log(f"诊断记录：{diagnostic}")
                        messagebox.showerror(record["title"], record["advice"] + (f"\n\n诊断记录：\n{diagnostic}" if diagnostic else "\n\n" + record["technical"]))
                    else:
                        self.status_var.set("处理失败，已有结果保留")
                        self._append_log(str(record))
                        messagebox.showerror("处理失败", str(record))
        except queue.Empty:
            pass
        self.after(100, self._drain_events)

    def _finish_controls(self):
        self._update_elapsed_value()
        self._running = False
        for widget in [self.input_entry, self.output_entry, self.choose_button,
                       self.output_button, self.refresh_button, self.settings_button, self.search_button, self.reader_button, *self.option_buttons, *self.merge_options]:
            widget.configure(state="normal")
        self.library_box.configure(state="readonly")
        self._refresh_library()
        latest = self.latest_output
        if latest and latest.name == "ai_package":
            latest = latest.parent
        for label, manifest in self._library_paths.items():
            if manifest.parent == latest:
                self.library_var.set(label)
                self._library_selected()
                break
        self.start_button.configure(state="normal")
        self.visualize_button.configure(state="normal")
        self.review_button.configure(state="normal")
        self.collection_button.configure(state="normal")
        self.append_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self._library_selected()

    def _append_log(self, message: str):
        tag = "error" if any(word in message for word in ("Error", "失败", "异常", "错误")) else "warning" if any(word in message for word in ("警告", "降级", "截断")) else ""
        self.log.configure(state="normal")
        self.log.insert("end", datetime.now().strftime("%H:%M:%S  "), "time")
        self.log.insert("end", message + "\n", tag)
        # 仅限制窗口缓存；解析器的磁盘日志和证据不受影响。
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 10000:
            self.log.delete("1.0", f"{lines - 10000}.0")
        self.log.configure(state="disabled")
        if self.follow_log_var.get():
            self.log.see("end")

    def _update_elapsed_value(self):
        if self._started_at is not None:
            seconds = int(time.monotonic() - self._started_at)
            self.elapsed_var.set(f"本次用时 {seconds // 60:02d}:{seconds % 60:02d}")


if __name__ == "__main__":
    BookExtractorApp().mainloop()
