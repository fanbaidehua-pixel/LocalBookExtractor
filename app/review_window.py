# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import os
import queue
import threading
from functools import partial
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from PIL import Image, ImageTk

from ai_package import _text_content
from book_review import PartialRecognizer, ReviewService, effective_records, read_records, read_state
from book_structure import element_fingerprint
from visualizer import TYPE_META


class ReviewWindow(tk.Toplevel):
    def __init__(self, parent, manifest_path: Path):
        super().__init__(parent)
        self.manifest_path = manifest_path.resolve()
        self.job = self.manifest_path.parent
        self.package = self.job / "ai_package"
        if not (self.package / "elements.jsonl").is_file():
            self.destroy()
            raise ValueError("请先生成AI资料包，再进行元素复核。")
        self.title("书籍复核 · " + self.job.name)
        self.geometry("1380x900")
        self.minsize(1100, 760)
        self.configure(bg="#0c1220")
        self.events = queue.Queue()
        self.records = []
        self.effective = []
        self.navigation = {}
        self.selected = None
        self.worker = None
        self.recognizer = None
        self._images = []
        self._candidate_window = None
        self.service = ReviewService()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.poll_timer = self.after(100, self._poll)
        self._background(partial(self.service.refresh, self.manifest_path), "正在加载元素和章节索引……")

    def _build(self):
        bar = ttk.Frame(self, padding=10)
        bar.pack(fill="x")
        ttk.Label(bar, text="PDF页：").pack(side="left")
        self.page_var = tk.StringVar(value="1")
        ttk.Entry(bar, textvariable=self.page_var, width=9).pack(side="left")
        ttk.Button(bar, text="跳转", command=self._filter).pack(side="left", padx=5)
        self.search_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search_var, width=24).pack(side="left", padx=5)
        ttk.Button(bar, text="搜索文字/编号（全书）", command=self._search_all).pack(side="left")
        ttk.Label(bar, text="印刷页码：").pack(side="left", padx=(10, 0))
        self.printed_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.printed_var, width=9).pack(side="left")
        ttk.Button(bar, text="保存页码", command=self._save_page).pack(side="left", padx=5)
        self.status_var = tk.StringVar(value="准备中")
        ttk.Label(self, textvariable=self.status_var, wraplength=1300).pack(fill="x", padx=12)

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=10, pady=8)
        left = ttk.Frame(body, width=320)
        body.add(left, weight=1)
        tabs = ttk.Notebook(left)
        tabs.pack(fill="both", expand=True)
        self.element_tree = ttk.Treeview(tabs, columns=("type", "text"), show="tree headings", selectmode="browse")
        self.element_tree.heading("#0", text="编号 / PDF页")
        self.element_tree.heading("type", text="类型")
        self.element_tree.heading("text", text="文字摘要")
        self.element_tree.column("#0", width=130, stretch=False)
        self.element_tree.column("type", width=65, stretch=False)
        self.element_tree.column("text", width=110)
        tabs.add(self.element_tree, text="元素")
        self.element_tree.bind("<<TreeviewSelect>>", self._select_element)
        self.issue_tree = ttk.Treeview(tabs, columns=("page",), show="tree headings", selectmode="browse")
        self.issue_tree.heading("#0", text="复核问题/候选")
        self.issue_tree.heading("page", text="PDF页")
        self.issue_tree.column("page", width=55, stretch=False)
        tabs.add(self.issue_tree, text="问题")
        self.issue_tree.bind("<<TreeviewSelect>>", self._select_issue)
        self.chapter_tree = ttk.Treeview(tabs, columns=("page",), show="tree headings", selectmode="browse")
        self.chapter_tree.heading("#0", text="章节目录（候选）")
        self.chapter_tree.heading("page", text="PDF页")
        self.chapter_tree.column("page", width=55, stretch=False)
        tabs.add(self.chapter_tree, text="章节")
        self.chapter_tree.bind("<<TreeviewSelect>>", self._select_chapter)

        right = ttk.Frame(body)
        body.add(right, weight=4)
        images = ttk.Frame(right)
        images.pack(fill="both", expand=True)
        images.columnconfigure(0, weight=2)
        images.columnconfigure(1, weight=1)
        images.rowconfigure(1, weight=1)
        ttk.Label(images, text="原页（蓝框：当前元素；可点击框选）").grid(row=0, column=0, sticky="w")
        ttk.Label(images, text="裁切证据（双击打开原尺寸）").grid(row=0, column=1, sticky="w")
        self.page_canvas = tk.Canvas(images, background="#10192b", highlightthickness=0)
        self.page_canvas.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        self.crop_canvas = tk.Canvas(images, background="#10192b", highlightthickness=0)
        self.crop_canvas.grid(row=1, column=1, sticky="nsew")
        self.page_canvas.bind("<Button-1>", self._pick_bbox)
        self.crop_canvas.bind("<Double-Button-1>", lambda event: self._open_crop())
        self.page_canvas.bind("<Configure>", lambda event: self._schedule_preview())
        self.preview_timer = None

        self.detail_var = tk.StringVar(value="选择元素后显示原始类型、章节及关联。")
        ttk.Label(right, textvariable=self.detail_var, wraplength=850, justify="left").pack(fill="x", pady=5)
        edits = ttk.Frame(right)
        edits.pack(fill="x")
        ttk.Label(edits, text="类型：").pack(side="left")
        self.type_var = tk.StringVar()
        ttk.Combobox(edits, textvariable=self.type_var, values=list(TYPE_META), width=20).pack(side="left")
        ttk.Label(edits, text="图注修正：").pack(side="left", padx=(10, 0))
        self.caption_var = tk.StringVar()
        ttk.Entry(edits, textvariable=self.caption_var).pack(side="left", fill="x", expand=True)
        ttk.Label(right, text="识别文字 / 人工修正（保存只建立修正层，不覆盖原识别）").pack(anchor="w", pady=(5, 0))
        self.editor = ScrolledText(right, height=7, wrap="word", font=("Microsoft YaHei UI", 10))
        self.editor.pack(fill="x", pady=4)
        actions = ttk.Frame(right)
        actions.pack(fill="x")
        self.save_button = ttk.Button(actions, text="保存修正", command=self._save_element)
        self.save_button.grid(row=0, column=0, sticky="w", pady=3)
        self.undo_button = ttk.Button(actions, text="撤销最近修正", command=self._undo)
        self.undo_button.grid(row=0, column=1, sticky="w", padx=6, pady=3)
        self.region_button = ttk.Button(actions, text="重识别当前元素区域", command=self._rerun_region)
        self.region_button.grid(row=0, column=2, sticky="w", pady=3)
        self.rerun_pages_var = tk.StringVar(value="1")
        ttk.Entry(actions, textvariable=self.rerun_pages_var, width=12).grid(row=1, column=0, sticky="w", pady=3)
        self.pages_button = ttk.Button(actions, text="重识别指定页", command=self._rerun_pages)
        self.pages_button.grid(row=1, column=1, sticky="w", padx=6, pady=3)
        ttk.Button(actions, text="取消重识别", command=self._cancel_rerun).grid(row=1, column=2, sticky="w", pady=3)
        bottom = ttk.Frame(self, padding=(10, 0, 10, 8))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="打开本书复核记录", command=lambda: os.startfile(self.job / "review")).pack(side="left")
        ttk.Button(bottom, text="查看最近一次重识别候选", command=self._latest_candidate).pack(side="left", padx=8)
        ttk.Label(bottom, text="候选关联和OCR准确性需对照原件；不自动合并，不自动替换。", style="Subtitle.TLabel").pack(side="left", padx=8)

    def _background(self, operation, message, kind="loaded"):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("请稍候", "当前复核任务尚未结束。", parent=self)
            return
        self.status_var.set(message)
        for button in (self.save_button, self.undo_button, self.region_button, self.pages_button):
            button.configure(state="disabled")
        # Workers must not become the last owner of a Tk window or Tcl variable.
        package, job, events = self.package, self.job, self.events
        def run():
            try:
                value = operation()
                if kind == "loaded":
                    records = read_records(package)
                    state = read_state(job)
                    value = (value, records, effective_records(records, state))
                events.put((kind, value))
            except Exception as exc:
                events.put(("error", f"{type(exc).__name__}: {exc}"))
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def _poll(self):
        try:
            while True:
                event, value = self.events.get_nowait()
                if event == "status":
                    self.status_var.set(value)
                    continue
                for button in (self.save_button, self.undo_button, self.region_button, self.pages_button):
                    button.configure(state="normal")
                if event == "loaded":
                    self.navigation, self.records, self.effective = value
                    self.record_map = {r["id"]: r for r in self.records}
                    self.effective_map = {r["id"]: r for r in self.effective}
                    self._populate_navigation()
                    self._filter()
                    self.status_var.set(f"已加载{len(self.records)}个元素；章节/关联为候选，人工修正独立保存。")
                elif event == "candidate":
                    self.status_var.set("局部识别完成；候选未替换原结果，请对照后采用。")
                    self._show_candidate(value)
                else:
                    self.status_var.set(value)
                    messagebox.showerror("复核任务未完成", value, parent=self)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.poll_timer = self.after(100, self._poll)

    def _populate_navigation(self):
        self.chapter_tree.delete(*self.chapter_tree.get_children())
        for node in self.navigation["chapters"]["nodes"]:
            parent = node["parent_id"] or ""
            self.chapter_tree.insert(parent, "end", iid=node["id"], text=node["title"], values=(node["pdf_page_start"],))
        issue_path = self.package / "review_issues.json"
        issues = json.loads(issue_path.read_text(encoding="utf-8")).get("issues", []) if issue_path.exists() else []
        self.issues = issues + self.navigation["review_candidates"]
        self.issue_tree.delete(*self.issue_tree.get_children())
        labels = {"model_warning": "模型警告", "classification_candidate": "分类待核对", "missing_bbox": "缺少边界框", "missing_model_page": "模型缺页"}
        for i, issue in enumerate(self.issues):
            self.issue_tree.insert("", "end", iid=str(i), text=labels.get(issue["kind"], issue["kind"]) + " " + issue.get("element_id", ""),
                                   values=(issue.get("page") or "未知",))

    def _clear_element(self):
        self.selected = None
        self.editor.delete("1.0", "end")
        self.type_var.set("")
        self.caption_var.set("")
        self.detail_var.set("本页没有选中的元素。")
        self.save_button.configure(state="disabled")
        self.region_button.configure(state="disabled")

    def _filter(self, all_pages=False):
        selected_id = self.selected["id"] if self.selected else None
        self._clear_element()
        self.element_tree.delete(*self.element_tree.get_children())
        try:
            page = int(self.page_var.get())
            count = len(self.navigation.get("page_map", []))
            if not 1 <= page <= count:
                raise ValueError()
        except ValueError:
            self.printed_var.set("")
            self.rerun_pages_var.set("")
            self.page_canvas.delete("all")
            self.crop_canvas.delete("all")
            self.page_image_size = None
            self.status_var.set("请输入有效PDF页码。")
            return
        self.rerun_pages_var.set(str(page))
        query = self.search_var.get().strip().casefold()
        visible = []
        for record in self.effective:
            if (all_pages or record["page"] == page) and (not query or query in (record["id"] + " " + str(record.get("text") or "") + " " + str(record.get("caption") or "")).casefold()):
                visible.append(record)
                self.element_tree.insert("", "end", iid=record["id"], text=f"{record['id']} / {record['page']}",
                                         values=(record["type"], str(record.get("text") or record.get("caption") or "")[:55]))
        row = next((row for row in self.navigation.get("page_map", []) if row["pdf_page"] == page), {})
        self.printed_var.set(row.get("printed_label") or "")
        if visible:
            target = selected_id if selected_id in {r["id"] for r in visible} else visible[0]["id"]
            self.element_tree.selection_set(target)
            self.element_tree.see(target)
        else:
            self._preview()

    def _search_all(self):
        self._filter(all_pages=True)

    def _select_element(self, event=None):
        selection = self.element_tree.selection()
        if not selection:
            return
        self.selected = self.effective_map[selection[0]]
        if not (self.worker and self.worker.is_alive()):
            self.save_button.configure(state="normal")
            self.region_button.configure(state="normal" if self.selected.get("crop_path") else "disabled")
        self.page_var.set(str(self.selected["page"]))
        self.rerun_pages_var.set(str(self.selected["page"]))
        self.type_var.set(self.selected["type"])
        self.caption_var.set(self.selected.get("caption") or "")
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.selected.get("text") or "")
        original = self.record_map[self.selected["id"]]
        relations = [r for r in self.navigation["relations"] if r["from_id"] == self.selected["id"]]
        relation_text = "; ".join(r["kind"] + " → " + ",".join(r.get("candidate_ids", [])) for r in relations)
        raw_excerpt = " ".join(str(original.get("text") or "").split())[:140]
        self.detail_var.set(f"{original['id']} · 原始类型 {original['type']} · {relation_text or '无关联候选'}\n原始文字摘要：{raw_excerpt or '无文字'}")
        row = next((r for r in self.navigation["page_map"] if r["pdf_page"] == self.selected["page"]), {})
        self.printed_var.set(row.get("printed_label") or "")
        self._preview()

    def _select_issue(self, event=None):
        values = self.issue_tree.selection()
        if not values:
            return
        issue = self.issues[int(values[0])]
        if issue.get("page"):
            self.search_var.set("")
            self.page_var.set(str(issue["page"]))
            self._filter()
            if issue.get("element_id") and self.element_tree.exists(issue["element_id"]):
                self.element_tree.selection_set(issue["element_id"])
        self.status_var.set(issue.get("detail", issue.get("note", "请对照原页复核。")))

    def _select_chapter(self, event=None):
        values = self.chapter_tree.selection()
        if values:
            node = next(n for n in self.navigation["chapters"]["nodes"] if n["id"] == values[0])
            self.search_var.set("")
            self.page_var.set(str(node["pdf_page_start"]))
            self._filter()
            if self.element_tree.exists(node["element_id"]):
                self.element_tree.selection_set(node["element_id"])

    def _schedule_preview(self):
        if self.preview_timer:
            self.after_cancel(self.preview_timer)
        self.preview_timer = self.after(150, self._preview)

    def _image(self, canvas, path):
        canvas.delete("all")
        if not path or not path.is_file():
            canvas.create_text(20, 20, anchor="nw", text="无可用图像", fill="white")
            return None
        with Image.open(path) as source:
            image = source.convert("RGB")
            image.thumbnail((max(100, canvas.winfo_width()-12), max(100, canvas.winfo_height()-12)), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(image, master=self)
        self._images.append(photo)
        canvas.create_image(6, 6, image=photo, anchor="nw")
        return image.size

    def _preview(self):
        self._images.clear()
        try:
            page = int(self.page_var.get())
            self.page_image_size = self._image(self.page_canvas, self.package / "source" / "pages" / f"page_{page:04d}.png")
            crop = self.selected.get("crop_path") if self.selected else None
            self._image(self.crop_canvas, self.package / crop if crop else None)
            if self.page_image_size:
                width, height = self.page_image_size
                for record in self.records:
                    bbox = record.get("bbox_normalized")
                    if record["page"] != page or not bbox:
                        continue
                    active = self.selected and record["id"] == self.selected["id"]
                    self.page_canvas.create_rectangle(6+bbox[0]*width, 6+bbox[1]*height, 6+bbox[2]*width, 6+bbox[3]*height,
                                                      outline="#20a6ff" if active else "#607d8b", width=3 if active else 1)
        except Exception as exc:
            self.status_var.set("预览未完成：" + str(exc))

    def _pick_bbox(self, event):
        if not self.page_image_size:
            return
        width, height = self.page_image_size
        x, y = (event.x-6)/width, (event.y-6)/height
        page = int(self.page_var.get())
        matches = [r for r in self.records if r["page"] == page and r.get("bbox_normalized")
                   and r["bbox_normalized"][0] <= x <= r["bbox_normalized"][2] and r["bbox_normalized"][1] <= y <= r["bbox_normalized"][3]]
        if matches:
            target = min(matches, key=lambda r: (r["bbox_normalized"][2]-r["bbox_normalized"][0])*(r["bbox_normalized"][3]-r["bbox_normalized"][1]))
            self.search_var.set("")
            self._filter()
            self.element_tree.selection_set(target["id"])
            self.element_tree.see(target["id"])

    def _open_crop(self):
        if self.selected and self.selected.get("crop_path"):
            os.startfile(self.package / self.selected["crop_path"])

    def _save_element(self):
        if (not self.selected or self.page_var.get().strip() != str(self.selected["page"])
                or self.element_tree.selection() != (self.selected["id"],)):
            self.status_var.set("页码或选中项已变更，请跳转到目标页并选中元素。")
            return
        element_id = self.selected["id"]
        expected = element_fingerprint(self.record_map[element_id])
        expected_view = element_fingerprint(self.selected)
        patch = {"type": self.type_var.get().strip(), "text": self.editor.get("1.0", "end-1c"), "caption": self.caption_var.get()}
        self._background(partial(self.service.save, self.manifest_path, element_id, patch,
                         expected_fingerprint=expected, expected_view=expected_view), "正在保存独立修正并更新索引……")

    def _save_page(self):
        try:
            page = int(self.page_var.get())
        except ValueError:
            return
        label = self.printed_var.get()
        self._background(partial(self.service.save, self.manifest_path, None, {"label": label}, printed_page=page), "正在保存印刷页码……")

    def _undo(self):
        self._background(partial(self.service.undo, self.manifest_path), "正在撤销最近修正……")

    def _rerun(self, page_text, element_id=None):
        if not messagebox.askyesno("本地局部重识别", "仅识别所选页/元素裁切，可能需要数分钟；原结果不覆盖。是否开始？", parent=self):
            return
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("请稍候", "当前复核任务尚未结束。", parent=self)
            return
        events = self.events
        self.recognizer = PartialRecognizer(lambda text: events.put(("status", text)))
        self._background(partial(self.recognizer.run, self.manifest_path, page_text, element_id), "正在启动本地局部识别……", kind="candidate")

    def _rerun_region(self):
        if self.selected:
            self._rerun(str(self.selected["page"]), self.selected["id"])

    def _rerun_pages(self):
        self._rerun(self.rerun_pages_var.get())

    def _cancel_rerun(self):
        if self.recognizer:
            self.recognizer.cancel()
            self.status_var.set("正在停止局部识别；主结果不会改变。")

    def _latest_candidate(self):
        runs = sorted((self.job / "review" / "reruns").glob("*/run.json"))
        ready = [p.parent for p in runs if json.loads(p.read_text(encoding="utf-8")).get("status") == "candidate_ready"]
        if ready:
            self._show_candidate(ready[-1])
        else:
            messagebox.showinfo("候选结果", "尚无已完成的局部识别结果。", parent=self)

    def _show_candidate(self, run_dir):
        metadata = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        middle = json.loads((run_dir / "export" / "middle_json.json").read_text(encoding="utf-8"))
        window = tk.Toplevel(self)
        window.title("局部识别候选（未自动采用）")
        window.geometry("1000x680")
        label = "PDF页 " + ",".join(map(str, metadata["source_pdf_pages"]))
        warning_count = len(metadata.get("warnings", []))
        ttk.Label(window, text=label + " · " + metadata["scope"] + f" · 模型警告 {warning_count} 条 · 采用时只填入当前元素编辑框，仍需保存", wraplength=950).pack(fill="x", padx=10, pady=8)
        if warning_count:
            ttk.Button(window, text="查看候选模型警告", command=lambda: messagebox.showwarning("模型警告", "\n".join(metadata["warnings"]), parent=window)).pack(anchor="w", padx=10)
        candidates = []
        tree = ttk.Treeview(window, columns=("page", "type"), height=7)
        tree.heading("#0", text="候选块")
        tree.heading("page", text="原PDF页")
        tree.heading("type", text="类型")
        tree.pack(fill="x", padx=10)
        for position, page in enumerate(middle["pages"]):
            source_page = metadata["page_mapping"][position]["source_pdf_page"]
            for block in page.get("blocks", []):
                if isinstance(block, dict):
                    candidates.append((source_page, block))
                    tree.insert("", "end", iid=str(len(candidates)-1), text=_text_content(block)[:80], values=(source_page, block.get("type")))
        comparison = ttk.Panedwindow(window, orient="horizontal")
        comparison.pack(fill="both", expand=True, padx=10, pady=8)
        old, new = ScrolledText(comparison, width=40, wrap="word"), ScrolledText(comparison, width=40, wrap="word")
        comparison.add(old, weight=1)
        comparison.add(new, weight=1)
        def show(event=None):
            if not tree.selection():
                return
            page, block = candidates[int(tree.selection()[0])]
            old.delete("1.0", "end")
            old.insert("1.0", "当前元素原始文字：\n" + str(self.record_map.get(self.selected["id"], {}).get("text") or "") if self.selected else "请在主窗口选择同页目标元素")
            new.delete("1.0", "end")
            new.insert("1.0", _text_content(block))
        tree.bind("<<TreeviewSelect>>", show)
        def adopt(whole_region=False):
            if (not tree.selection() and not whole_region) or not self.selected:
                return
            if whole_region:
                if metadata["scope"] != "element_crop" or not candidates:
                    return
                page = metadata["source_pdf_pages"][0]
                text = "\n\n".join(_text_content(block) for _, block in candidates)
            else:
                page, block = candidates[int(tree.selection()[0])]
                text = _text_content(block)
            if page != self.selected["page"] or (metadata.get("element_id") and metadata["element_id"] != self.selected["id"]):
                messagebox.showerror("目标不一致", "请在主窗口选择对应页/区域的元素，避免错配。", parent=window)
                return
            expected = metadata.get("original_element_fingerprint")
            if expected and expected != element_fingerprint(self.record_map[self.selected["id"]]):
                messagebox.showerror("原元素已变化", "生成此候选后原元素已改变，请重新识别，避免采用旧区域结果。", parent=window)
                return
            if not whole_region and len(candidates) > 1:
                if not messagebox.askyesno("只采用一个块", "该候选包含多个识别块。本操作只将所选块填入当前元素全文编辑框，其他块不会一并填入。确认目标对应且内容完整？", parent=window):
                    return
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", text)
            self.status_var.set("候选文字已填入，尚未保存；请对照裁切证据。")
        ttk.Button(window, text="将选中候选填入当前元素（尚未保存）", command=adopt).pack(pady=6)
        if metadata["scope"] == "element_crop":
            ttk.Button(window, text="填入整个区域的全部候选文字（尚未保存）", command=lambda: adopt(True)).pack(pady=4)
        if candidates:
            tree.selection_set("0")

    def _close(self):
        if self.worker and self.worker.is_alive():
            if self.recognizer:
                self.recognizer.cancel()
            self.status_var.set("等待当前任务安全结束后关闭……")
            self.after(200, self._wait_close)
        else:
            self.destroy()

    def _wait_close(self):
        if self.worker and self.worker.is_alive():
            self.after(200, self._wait_close)
        else:
            self.destroy()

    def destroy(self):
        # Tcl resources must be released on the GUI thread, not by a later
        # garbage collection in a recognition/loading worker.
        for timer in (getattr(self, "poll_timer", None), getattr(self, "preview_timer", None)):
            if timer:
                try:
                    self.after_cancel(timer)
                except tk.TclError:
                    pass
        if hasattr(self, "_images"):
            self._images.clear()
        for key, value in list(self.__dict__.items()):
            if isinstance(value, tk.Variable):
                del self.__dict__[key]
        super().destroy()
