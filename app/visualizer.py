# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
import os
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk
from tkinter import font as tkfont
from typing import Iterable
from record_io import checked_view, json_rows


TYPE_META = {
    "doc_title": ("文档标题", "#8b5cf6"),
    "paragraph_title": ("章节标题", "#a855f7"),
    "text": ("正文", "#3978f6"),
    "ref_text": ("参考文字", "#5b8def"),
    "list": ("列表", "#60a5fa"),
    "image": ("图片", "#22b573"),
    "chart": ("图表", "#14b8a6"),
    "table": ("表格", "#f59e0b"),
    "equation": ("公式", "#ef5b5b"),
    "code": ("代码", "#64748b"),
    "header": ("页眉", "#94a3b8"),
    "footer": ("页脚", "#94a3b8"),
    "page_number": ("页码", "#94a3b8"),
    "unknown": ("其他", "#7c8aa5"),
    "speaker_note": ("讲者备注", "#7c8aa5"),
    "shape": ("课件图形", "#22b573"),
    "group": ("组合元素", "#14b8a6"),
}


@dataclass(slots=True)
class MapElement:
    element_id: str
    page: int
    order: int
    kind: str
    weight: float
    text: str
    caption: str
    crop_path: Path | None


def _weight(record: dict) -> float:
    bbox = record.get("bbox_normalized")
    if isinstance(bbox, list) and len(bbox) == 4:
        try:
            area = max(0.0, (float(bbox[2]) - float(bbox[0])) * (float(bbox[3]) - float(bbox[1])))
            if area > 0:
                return area
        except (TypeError, ValueError):
            pass
    text = str(record.get("text") or "")
    return max(0.002, min(len(text) / 1500, 0.25))


def load_book_map(manifest_path: Path) -> tuple[str, list[MapElement]]:
    manifest_path = manifest_path.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    job_dir = manifest_path.parent
    title = Path(manifest.get("source", {}).get("original_path", job_dir.name)).stem
    elements_path = job_dir / "ai_package" / "elements.jsonl"
    records: list[dict] = []
    if elements_path.is_file():
        index_path = elements_path.parent / "index.json"
        if index_path.is_file():
            index = json.loads(index_path.read_text(encoding="utf-8"))
            records = list(checked_view(elements_path.parent, index))
        else:
            records = list(json_rows(elements_path))
    else:
        for page in manifest.get("pages", []):
            page_no = int(page.get("page", 0))
            width = max(float(page.get("width_points", 1)), 1)
            height = max(float(page.get("height_points", 1)), 1)
            order = 0
            for block in page.get("text_blocks", []):
                order += 1
                bbox = block.get("bbox")
                normalized = None
                if isinstance(bbox, list) and len(bbox) == 4:
                    normalized = [bbox[0] / width, bbox[1] / height, bbox[2] / width, bbox[3] / height]
                records.append({
                    "id": f"P{page_no:04d}-T{order:04d}", "page": page_no, "order": order,
                    "type": "text", "bbox_normalized": normalized, "text": block.get("text"),
                })
            for image_no, image in enumerate(page.get("images", []), start=1):
                records.append({
                    "id": f"P{page_no:04d}-I{image_no:04d}", "page": page_no, "order": order + image_no,
                    "type": "image", "bbox_normalized": None, "caption": image.get("role", ""),
                    "crop_path": image.get("path"),
                })
            for table_no, table in enumerate(page.get("tables", []), start=1):
                bbox = table.get("bbox")
                normalized = None
                if isinstance(bbox, list) and len(bbox) == 4:
                    normalized = [bbox[0] / width, bbox[1] / height, bbox[2] / width, bbox[3] / height]
                records.append({
                    "id": f"P{page_no:04d}-B{table_no:04d}", "page": page_no,
                    "order": order + len(page.get("images", [])) + table_no, "type": "table",
                    "bbox_normalized": normalized, "caption": f"{table.get('rows', 0)} 行",
                    "crop_path": table.get("image"),
                })

    elements: list[MapElement] = []
    for position, record in enumerate(records, start=1):
        crop_value = record.get("crop_path") or record.get("mineru_asset_path")
        crop_path = None
        if crop_value:
            candidates = [
                job_dir / "ai_package" / crop_value,
                job_dir / crop_value,
                job_dir / "document" / crop_value,
            ]
            for candidate in candidates:
                candidate = candidate.resolve()
                if candidate.is_relative_to(job_dir) and candidate.is_file():
                    crop_path = candidate
                    break
        elements.append(MapElement(
            element_id=str(record.get("id") or f"E{position:06d}"),
            page=int(record.get("page") or 0),
            order=int(record.get("order") or position),
            kind=str(record.get("type") or "unknown"),
            weight=_weight(record),
            text=str(record.get("text") or ""),
            caption=str(record.get("caption") or ""),
            crop_path=crop_path,
        ))
    return title, elements


def binary_treemap(items: list[tuple[object, float]], rect: tuple[float, float, float, float]) -> list[tuple[object, tuple[float, float, float, float]]]:
    if not items:
        return []
    x, y, width, height = rect
    if len(items) == 1:
        return [(items[0][0], rect)]
    total = sum(max(weight, 0.000001) for _, weight in items)
    running = 0.0
    split_at = 1
    best = total
    for index, (_, weight) in enumerate(items[:-1], start=1):
        running += max(weight, 0.000001)
        difference = abs(total / 2 - running)
        if difference < best:
            best = difference
            split_at = index
    first, second = items[:split_at], items[split_at:]
    first_weight = sum(max(weight, 0.000001) for _, weight in first)
    ratio = first_weight / total
    if width >= height:
        first_rect = (x, y, width * ratio, height)
        second_rect = (x + width * ratio, y, width * (1 - ratio), height)
    else:
        first_rect = (x, y, width, height * ratio)
        second_rect = (x, y + height * ratio, width, height * (1 - ratio))
    return binary_treemap(first, first_rect) + binary_treemap(second, second_rect)


def _shade(hex_color: str, factor: float) -> str:
    factor = max(0.72, min(1.12, factor))
    values = [int(hex_color[index:index + 2], 16) for index in (1, 3, 5)]
    values = [max(0, min(255, round(value * factor))) for value in values]
    return "#" + "".join(f"{value:02x}" for value in values)


class BookMapWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, manifest_path: Path):
        super().__init__(parent)
        self.title_text, self.elements = load_book_map(manifest_path)
        self.title(f"书籍可视化 · {self.title_text}")
        self.geometry("1180x760")
        self.minsize(820, 560)
        self.configure(bg="#0c1220")
        self._canvas_items: dict[int, MapElement] = {}
        self._hit_boxes: dict[int, tuple[float, float, float, float]] = {}
        self._rect_by_element = {}
        self._highlighted_items = set()
        self._selected: MapElement | None = None
        self._draw_timer = None
        self._hover_timer = None
        self._hover_key = None
        self._view_key = None
        self._applied_filter = (0, "全部类型")
        self._visible_elements = []
        self._list_elements = {}
        self._syncing_list = False
        self._build_ui()
        self._schedule_draw()

    def _build_ui(self) -> None:
        header = ttk.Frame(self, padding=(18, 14, 18, 8))
        header.pack(fill="x")
        ttk.Label(header, text=self.title_text, style="Title.TLabel").pack(side="left")
        pages = max((element.page for element in self.elements), default=0)
        ttk.Label(
            header, text=f"{pages} 页 · {len(self.elements)} 个元素 · 面积是识别框权重（可能重叠）",
            style="Subtitle.TLabel",
        ).pack(side="right", pady=(10, 0))
        navigation = ttk.Frame(self, padding=(18, 0, 18, 8))
        navigation.pack(fill="x")
        ttk.Label(navigation, text="定位页码（0=全书）：").pack(side="left")
        self.page_filter = tk.StringVar(value="0")
        ttk.Spinbox(navigation, from_=0, to=pages, width=7, textvariable=self.page_filter).pack(side="left")
        self.type_filter = tk.StringVar(value="全部类型")
        ttk.Combobox(navigation, textvariable=self.type_filter, state="readonly", width=20,
                     values=["全部类型"] + sorted({e.kind for e in self.elements})).pack(side="left", padx=8)
        ttk.Button(navigation, text="应用筛选", command=self._apply_filters).pack(side="left")
        ttk.Button(navigation, text="全书总览", command=self._reset_view).pack(side="left", padx=8)

        legend = ttk.Frame(self, padding=(18, 2, 18, 10))
        legend.pack(fill="x")
        counts: dict[str, int] = {}
        for element in self.elements:
            counts[element.kind] = counts.get(element.kind, 0) + 1
        for kind, count in sorted(counts.items(), key=lambda item: -item[1]):
            label, color = TYPE_META.get(kind, (kind, TYPE_META["unknown"][1]))
            item = tk.Label(legend, text=f"  {label} {count}  ", bg=color, fg="white", font=("Microsoft YaHei UI", 9))
            item.pack(side="left", padx=(0, 6), pady=2)

        body = ttk.Frame(self, padding=(18, 0, 18, 18))
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, bg="#10192b", highlightthickness=0, cursor="arrow")
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.canvas.bind("<Configure>", self._schedule_draw)
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<Leave>", self._leave_canvas)
        self.canvas.bind("<Button-1>", self._select)

        detail = ttk.Frame(body, style="Card.TFrame", padding=14, width=320)
        detail.grid(row=0, column=1, sticky="ns")
        detail.grid_propagate(False)
        ttk.Label(detail, text="元素详情", style="Card.TLabel", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
        self.detail_var = tk.StringVar(value=self._help_text())
        self.detail_text = tk.Text(detail, height=6, width=24, wrap="word", state="disabled", relief="flat",
                                   bg="#151f33", fg="#d9e4f5", font=("Microsoft YaHei UI", 9), padx=0, pady=4)
        self.detail_text.pack(fill="x", pady=(8, 8))
        self.detail_var.trace_add("write", self._sync_detail)
        self._sync_detail()
        self.open_button = ttk.Button(detail, text="打开裁切图", command=self._open_selected, state="disabled")
        self.open_button.pack(anchor="w")
        self.page_button = ttk.Button(detail, text="只看选中元素所在页", command=self._focus_page, state="disabled")
        self.page_button.pack(anchor="w", pady=5)
        ttk.Button(detail, text="取消选择", command=self._clear_selection).pack(anchor="w")
        ttk.Label(detail, text="精确选择（与当前筛选同步）", style="Card.TLabel").pack(anchor="w", pady=(10, 4))
        list_frame = ttk.Frame(detail, style="Card.TFrame")
        list_frame.pack(fill="both", expand=True)
        style = ttk.Style(self)
        style.configure("Map.Treeview", background="#10192b", fieldbackground="#10192b", foreground="#d9e4f5",
                        font=("Microsoft YaHei UI", 9), rowheight=26)
        style.map("Map.Treeview", background=[("selected", "#3978f6")], foreground=[("selected", "white")])
        self.element_list = ttk.Treeview(list_frame, columns=("page", "kind"), show="tree headings", height=4, selectmode="browse", style="Map.Treeview")
        self.element_list.heading("#0", text="元素编号")
        self.element_list.heading("page", text="页")
        self.element_list.heading("kind", text="类型")
        self.element_list.column("#0", width=150, minwidth=100, stretch=True)
        self.element_list.column("page", width=40, minwidth=30, stretch=False)
        self.element_list.column("kind", width=64, minwidth=50, stretch=False)
        scroll = ttk.Scrollbar(list_frame, command=self.element_list.yview)
        self.element_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.element_list.pack(side="left", fill="both", expand=True)
        self.element_list.bind("<<TreeviewSelect>>", self._select_list)

    @staticmethod
    def _help_text():
        return "悬停片刻预览；单击选择。\n打开图片请按下方按钮，不响应双击。\n色块过小时，请定位页码或从列表精确选择。"

    def _sync_detail(self, *_args):
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", self.detail_var.get())
        self.detail_text.configure(state="disabled")

    def _draw(self) -> None:
        if self._draw_timer is not None:
            self.after_cancel(self._draw_timer)
            self._draw_timer = None
        self._cancel_hover()
        width = self.canvas.winfo_width()
        height = self.canvas.winfo_height()
        if width < 20 or height < 20:
            return
        groups: dict[str, list[MapElement]] = {}
        page_filter, type_filter = self._applied_filter
        for element in self.elements:
            if page_filter and element.page != page_filter:
                continue
            if type_filter != "全部类型" and element.kind != type_filter:
                continue
            groups.setdefault(element.kind, []).append(element)
        self.canvas.delete("all")
        self._canvas_items.clear()
        self._hit_boxes.clear()
        self._rect_by_element.clear()
        self._highlighted_items.clear()
        visible = [element for values in groups.values() for element in values]
        view_key = self._applied_filter
        if view_key != self._view_key:
            self._visible_elements = sorted(visible, key=lambda element: (element.page, element.order))
            self._populate_list()
            self._view_key = view_key
        if self._selected and not any(element is self._selected for element in visible):
            self._clear_selection()
        font = tkfont.Font(self.canvas, family="Microsoft YaHei UI", size=8)
        group_items = [(kind, sum(element.weight for element in values)) for kind, values in groups.items()]
        group_items.sort(key=lambda item: item[1], reverse=True)
        for kind, group_rect in binary_treemap(group_items, (6, 6, width - 12, height - 12)):
            gx, gy, gw, gh = group_rect
            label, base_color = TYPE_META.get(str(kind), (str(kind), TYPE_META["unknown"][1]))
            self.canvas.create_rectangle(gx, gy, gx + gw, gy + gh, outline="#d8e3f5", width=2)
            inner = (gx + 3, gy + 18, max(gw - 6, 0), max(gh - 21, 0))
            values = sorted(groups[str(kind)], key=lambda element: (element.page, element.order))
            element_items = [(element, element.weight) for element in values]
            for position, (element, rect) in enumerate(binary_treemap(element_items, inner)):
                x, y, block_width, block_height = rect
                if block_width < 2 or block_height < 2:
                    continue
                fill = _shade(base_color, 0.84 + (position % 5) * 0.055)
                item_id = self.canvas.create_rectangle(
                    x + 0.5, y + 0.5, x + block_width - 0.5, y + block_height - 0.5,
                    fill=fill, outline="#10192b", width=1,
                )
                self._canvas_items[item_id] = element
                self._rect_by_element.setdefault(id(element), []).append(item_id)
                self._hit_boxes[item_id] = (x + 0.5, y + 0.5, x + block_width - 0.5, y + block_height - 0.5)
                text = f"P{element.page} · {element.element_id.split('-')[-1]}"
                if font.measure(text) <= block_width - 8 and font.metrics("linespace") <= block_height - 6:
                    self.canvas.create_text(
                        x + 4, y + 3, anchor="nw", text=text,
                        fill="white", font=font,
                    )
            group_text = f"{label} · {len(values)}"
            group_font = tkfont.Font(self.canvas, family="Microsoft YaHei UI", size=9, weight="bold")
            if group_font.measure(group_text) <= gw - 12 and gh > group_font.metrics("linespace") + 6:
                self.canvas.create_text(gx + 6, gy + 4, anchor="nw", text=group_text, fill="white", font=group_font)
        if not visible:
            self.detail_var.set("当前筛选没有元素，请更换页码或类型。")
        elif self._selected:
            self._apply_selection(self._selected)
        else:
            self._clear_selection()

    def _populate_list(self):
        self._syncing_list = True
        try:
            children = self.element_list.get_children()
            if children:
                self.element_list.delete(*children)
            self._list_elements.clear()
            for index, element in enumerate(self._visible_elements):
                key = f"element-{index}"
                label = TYPE_META.get(element.kind, (element.kind, ""))[0]
                self.element_list.insert("", "end", iid=key, text=element.element_id, values=(element.page, label))
                self._list_elements[key] = element
        finally:
            self._syncing_list = False

    def _schedule_draw(self, _event=None):
        if self._draw_timer is not None:
            self.after_cancel(self._draw_timer)
        self._draw_timer = self.after(150, self._draw)

    def _reset_view(self):
        self.page_filter.set("0")
        self.type_filter.set("全部类型")
        self._apply_filters()

    def _apply_filters(self):
        try:
            page = int(self.page_filter.get())
        except ValueError:
            self.detail_var.set("请输入有效页码；0 表示全书。当前视图与选择未改变。")
            return
        max_page = max((element.page for element in self.elements), default=0)
        kind = self.type_filter.get()
        if not 0 <= page <= max_page:
            self.detail_var.set(f"页码范围是 0 到 {max_page}；当前视图与选择未改变。")
            return
        if kind not in {"全部类型"} | {element.kind for element in self.elements}:
            self.detail_var.set("类型无效；当前视图与选择未改变。")
            return
        self._applied_filter = (page, kind)
        self._draw()

    def _element_at(self, event) -> MapElement | None:
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        overlapping = self.canvas.find_overlapping(x, y, x, y)
        for item_id in reversed(overlapping):
            bounds = self._hit_boxes.get(item_id)
            if bounds and bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]:
                return self._canvas_items[item_id]
        return None

    def _clickable(self, element):
        return any(self._hit_boxes[item][2] - self._hit_boxes[item][0] >= 12 and
                   self._hit_boxes[item][3] - self._hit_boxes[item][1] >= 12
                   for item in self._rect_by_element.get(id(element), []))

    def _describe(self, element: MapElement) -> str:
        label = TYPE_META.get(element.kind, (element.kind, ""))[0]
        excerpt = element.caption or element.text or "无文字说明"
        excerpt = " ".join(excerpt.split())
        if len(excerpt) > 260:
            excerpt = excerpt[:260] + "……"
        crop = "有裁切图" if element.crop_path else "通过原页与坐标复核"
        return f"{element.element_id}\n\n第 {element.page} 页 · {label}\n{crop}\n\n{excerpt}"

    def _hover(self, event) -> None:
        if self._selected is not None:
            return
        element = self._element_at(event)
        key = element.element_id if element else None
        if key == self._hover_key:
            return
        self._cancel_hover()
        self._hover_key = key
        if element:
            self._hover_timer = self.after(220, lambda: self._show_hover(element))
        else:
            self.detail_var.set(self._help_text())

    def _show_hover(self, element):
        self._hover_timer = None
        if self._selected is None:
            self.detail_var.set("预览（未选中）\n" + self._describe(element))

    def _cancel_hover(self):
        if self._hover_timer is not None:
            self.after_cancel(self._hover_timer)
            self._hover_timer = None
        self._hover_key = None

    def _leave_canvas(self, _event=None):
        self._cancel_hover()
        if self._selected is None:
            self.detail_var.set(self._help_text())

    def _select(self, event) -> None:
        self._cancel_hover()
        element = self._element_at(event)
        if element is None:
            # 点在缝隙或空白处不解除锁定；解除必须使用明确的“取消选择”。
            return
        if element and not self._clickable(element):
            if self._selected:
                self.detail_var.set("色块太小，保持原选择。\n" + self._describe(self._selected))
                return
            self._clear_selection()
            self.detail_var.set("色块太小，未选择任何元素。\n请定位页码，或从右侧列表精确选择。")
            return
        self._apply_selection(element)

    def _apply_selection(self, element):
        self._selected = element
        self.detail_var.set("已锁定（再次单击才更换）\n" + self._describe(element) if element else self._help_text())
        self.open_button.configure(state="normal" if element and element.crop_path and element.crop_path.is_file() else "disabled")
        self.page_button.configure(state="normal" if element else "disabled")
        selected_items = set(self._rect_by_element.get(id(element), []))
        for item in self._highlighted_items - selected_items:
            self.canvas.itemconfigure(item, outline="#10192b", width=1)
        for item in selected_items:
            self.canvas.itemconfigure(item, outline="white", width=2)
        self._highlighted_items = selected_items
        keys = [key for key, candidate in self._list_elements.items() if candidate is element]
        current = self.element_list.selection()
        target = tuple(keys)
        if current != target:
            if keys:
                self.element_list.selection_set(keys)
                self.element_list.see(keys[0])
            elif current:
                self.element_list.selection_remove(current)

    def _clear_selection(self):
        self._cancel_hover()
        self._apply_selection(None)

    def _select_list(self, _event=None):
        if self._syncing_list:
            return
        keys = self.element_list.selection()
        if keys:
            self._cancel_hover()
            self._apply_selection(self._list_elements.get(keys[0]))

    def _focus_page(self):
        if self._selected:
            self.page_filter.set(str(self._selected.page))
            self._apply_filters()

    def destroy(self):
        for timer in (self._draw_timer, self._hover_timer):
            if timer is not None:
                self.after_cancel(timer)
        super().destroy()

    def _open_selected(self, _event=None) -> None:
        element = self._selected
        if element and element.crop_path and element.crop_path.is_file():
            os.startfile(element.crop_path)
