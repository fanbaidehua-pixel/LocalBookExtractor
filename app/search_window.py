# SPDX-License-Identifier: AGPL-3.0-only
"""Local search workbench; workers never access Tk objects or open files externally."""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox

from PIL import Image, ImageTk
from material_search import SearchIndex
from visualizer import TYPE_META
from advanced_search import search as advanced_search
from material_search import normalized


def hit_summary(hit, terms, limit=64):
    content = (hit.entry.text + '\n' + hit.entry.structure).strip() or hit.evidence
    text = ' '.join(content.split())
    if not text:
        return '无可识别文字，查看裁切图或原页'
    # Locate a keyword through a normalization offset map (OCR whitespace/full width).
    folded, offsets = [], []
    for i, char in enumerate(text):
        for part in normalized(char):
            folded.append(part)
            offsets.append(i)
    haystack = ''.join(folded)
    positions = [haystack.find(normalized(term)) for term in terms if normalized(term)]
    positions = [position for position in positions if position >= 0]
    start = max(0, offsets[min(positions)]-16) if positions else 0
    return ('…' if start else '') + text[start:start+limit] + ('…' if start+limit < len(text) else '')


def source_choices(entries):
    """Only add a path for duplicate titles. Identity is always the source key."""
    from collections import Counter
    sources = {entry.source_key: entry.source for entry in entries}
    counts = Counter(sources.values())
    labels = {}
    for key, title in sorted(sources.items(), key=lambda pair: (pair[1], pair[0])):
        name = title if counts[title] == 1 and title != '全部来源' else f'{title} · {key}'
        while name in labels or name == '全部来源':
            name += ' · ' + key
        labels[name] = key
    return labels


class SearchWindow(tk.Toplevel):
    PAGE_SIZE = 200

    def __init__(self, parent, manifests):
        super().__init__(parent)
        self.title('跨资料检索 · 文字 / 图片 / 公式 / 表格')
        self.geometry('1180x800')
        self.minsize(1000, 720)
        self.configure(bg='#0c1220')
        self.manifests = list(dict.fromkeys(Path(path).resolve() for path in manifests))
        self.index = None
        self.hits = []
        self.filtered = []
        self.offset = 0
        self.rows = {}
        self.selected_hit = None
        self._photo = None
        self._events = queue.Queue()
        self._generation = 0
        self._closed = False
        self.advanced_conditions = None
        self._source_keys = {}
        self.highlight_terms = []
        self._build()
        self._timer = self.after(100, self._poll)
        self._load()

    def _build(self):
        top = ttk.Frame(self, padding=16)
        top.pack(fill='x')
        ttk.Label(top, text='跨资料检索', style='Title.TLabel').pack(anchor='w')
        ttk.Label(top, text='直接命中与邻近候选分开标注；联想来自资料共现，不是AI语义理解。', style='Subtitle.TLabel').pack(anchor='w')
        bar = ttk.Frame(top)
        bar.pack(fill='x', pady=(12, 0))
        self.query_var = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.query_var)
        self.query_entry = entry
        entry.pack(side='left', fill='x', expand=True)
        entry.bind('<Return>', lambda event: self._search())
        self.search_button = ttk.Button(bar, text='检索', style='Accent.TButton', command=self._search, state='disabled')
        self.search_button.pack(side='left', padx=8)
        self.reload_button = ttk.Button(bar, text='刷新索引', command=self._load)
        self.reload_button.pack(side='left')
        ttk.Button(bar, text='载入警告', command=self._warnings).pack(side='left', padx=8)
        ttk.Button(bar, text='高级搜索', command=self._advanced).pack(side='left')
        ttk.Button(bar, text='返回普通', command=self._basic).pack(side='left', padx=6)
        self.condition_var = tk.StringVar(value='普通搜索：多个关键词需全部命中。')
        ttk.Label(top, textvariable=self.condition_var, wraplength=1100).pack(fill='x', pady=(6, 0))
        filters = ttk.Frame(top)
        filters.pack(fill='x', pady=(8, 0))
        self.source_var = tk.StringVar(value='全部来源')
        self.source_box = ttk.Combobox(filters, textvariable=self.source_var, state='readonly', values=['全部来源'], width=28)
        self.source_box.pack(side='left')
        self.source_box.bind('<<ComboboxSelected>>', lambda event: self._filter())
        self.kind_var = tk.StringVar(value='全部类型')
        types = ['全部类型', '文字', '图片 / 图表', '公式', '表格']
        type_box = ttk.Combobox(filters, textvariable=self.kind_var, state='readonly', values=types, width=15)
        type_box.pack(side='left', padx=8)
        type_box.bind('<<ComboboxSelected>>', lambda event: self._filter())
        self.context_var = tk.BooleanVar(value=True)
        self.direct_only_var = tk.BooleanVar(value=False)
        # TCheckbutton background is designed for cards in the main app.
        options = ttk.Frame(filters, style='Card.TFrame')
        options.pack(side='left')
        ttk.Checkbutton(options, text='包含邻近 / 同页候选', variable=self.context_var, command=self._search).pack()
        ttk.Checkbutton(options, text='只看直接命中', variable=self.direct_only_var, command=self._filter).pack()
        self.suggestions = ttk.Frame(self, padding=(16, 0, 16, 8))
        self.suggestions.pack(fill='x')
        self.status_var = tk.StringVar(value='正在本地读取已生成资料包……')
        status_label = ttk.Label(self, textvariable=self.status_var, style='Subtitle.TLabel', wraplength=1100)
        status_label.pack(fill='x', padx=16, pady=(0, 8))
        status_label.bind('<Configure>', lambda event: status_label.configure(wraplength=max(200, event.width)))
        body = ttk.Frame(self, padding=(16, 0, 16, 16))
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        table_frame = ttk.Frame(left)
        table_frame.pack(fill='both', expand=True)
        style = ttk.Style(self)
        style.configure('Search.Treeview', background='#10192b', fieldbackground='#10192b', foreground='#e7edf8', rowheight=28)
        style.map('Search.Treeview', background=[('selected', '#3978f6')], foreground=[('selected', 'white')])
        self.table = ttk.Treeview(table_frame, columns=('kind', 'page', 'reason'), show='tree headings', selectmode='browse', style='Search.Treeview')
        self.table.heading('#0', text='命中摘要 / 来源（编号在详情）')
        self.table.column('#0', width=230, minwidth=130)
        for name, title, width in [('kind', '类型', 70), ('page', '页', 40), ('reason', '命中依据', 170)]:
            self.table.heading(name, text=title)
            self.table.column(name, width=width, minwidth=35, stretch=name == 'reason')
        scroll = ttk.Scrollbar(table_frame, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.table.pack(side='left', fill='both', expand=True)
        self.table.bind('<<TreeviewSelect>>', self._select)
        paging = ttk.Frame(left)
        paging.pack(fill='x', pady=(8, 0))
        self.previous_button = ttk.Button(paging, text='上一批', command=lambda: self._page(-1), state='disabled')
        self.previous_button.pack(side='left')
        self.next_button = ttk.Button(paging, text='下一批', command=lambda: self._page(1), state='disabled')
        self.next_button.pack(side='left', padx=8)
        self.page_var = tk.StringVar()
        ttk.Label(paging, textvariable=self.page_var).pack(side='left')
        right = ttk.Frame(body, style='Card.TFrame', padding=12)
        right.grid(row=0, column=1, sticky='nsew')
        detail_frame = ttk.Frame(right, style='Card.TFrame')
        detail_frame.pack(fill='x')
        self.detail = tk.Text(detail_frame, height=8, wrap='word', state='disabled', bg='#151f33', fg='#e7edf8', relief='flat', font=('Microsoft YaHei UI', 9))
        detail_scroll = ttk.Scrollbar(detail_frame, command=self.detail.yview)
        self.detail.configure(yscrollcommand=detail_scroll.set)
        detail_scroll.pack(side='right', fill='y')
        self.detail.pack(side='left', fill='x', expand=True)
        self.preview = tk.Canvas(right, height=160, bg='#10192b', highlightthickness=0)
        self.preview.pack(fill='both', expand=True, pady=8)
        buttons = ttk.Frame(right, style='Card.TFrame')
        buttons.pack(fill='x')
        self.crop_button = ttk.Button(buttons, text='打开裁切图', command=lambda: self._open('crop'), state='disabled')
        self.crop_button.pack(side='left')
        self.original_button = ttk.Button(buttons, text='打开原页', command=lambda: self._open('preview'), state='disabled')
        self.original_button.pack(side='left', padx=8)
        self._clear_selection()

    def _load(self):
        self._generation += 1
        generation = self._generation
        self.index = None
        self.hits = []
        self._filter()
        self._show_suggestions([])
        self.search_button.configure(state='disabled')
        self.status_var.set('正在本地读取索引；只读已有资料，不运行OCR……')
        manifests = tuple(self.manifests)
        events = self._events
        def work():
            try:
                index = SearchIndex.load(manifests, lambda message: events.put((generation, 'loading', message)))
                events.put((generation, 'loaded', index))
            except Exception as exc:
                events.put((generation, 'error', str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def _search(self):
        if self.index is None:
            return
        query = self.query_var.get().strip()
        conditions = self.advanced_conditions
        if conditions:
            from dataclasses import replace
            conditions = replace(conditions, include_context=self.context_var.get())
            self.advanced_conditions = conditions
            self.query_entry.configure(state='disabled')
            try:
                _, self.highlight_terms = conditions.compile()
            except ValueError as exc:
                messagebox.showerror('搜索条件错误', str(exc), parent=self)
                return
            query = ' '.join(self.highlight_terms)
            scopes = {'element': '同一元素', 'page': '同一页', 'near': '邻近元素'}
            self.condition_var.set(f'高级搜索 · {scopes[conditions.scope]} · 必须：{conditions.required or "无"} · 任一：{conditions.any_of or "无"} · 排除：{conditions.excluded or "无"}\n'
                                   f'短语：{conditions.phrase or "无"} · 表达式：{conditions.expression or "无"} · 来源 {len(conditions.sources) or "全部"} · 类型 {len(conditions.kinds) or "全部"} · 页 {conditions.page_start or "不限"}–{conditions.page_end or "不限"}')
        else:
            self.query_entry.configure(state='normal')
            self.highlight_terms = [normalized(term) for term in query.replace(',', ' ').replace('，', ' ').split()]
            self.condition_var.set('普通搜索：多个关键词需全部命中。')
        self._generation += 1
        generation = self._generation
        index, context = self.index, self.context_var.get()
        self.hits = []
        self._filter()
        self._show_suggestions([])
        self.status_var.set('正在检索：' + query if query else '请输入关键词；多个词以空格分隔，需全部命中。')
        if not query:
            return
        events = self._events
        def work():
            try:
                hits = advanced_search(index, conditions) if conditions else index.search(query, context)
                suggestions = index.suggest(query, hits)
                if not hits and not conditions:
                    suggestions = index.spelling_suggestions(query)
                events.put((generation, 'results', (hits, suggestions)))
            except Exception as exc:
                events.put((generation, 'error', str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        if self._closed:
            return
        try:
            while True:
                generation, event, value = self._events.get_nowait()
                if generation != self._generation:
                    continue
                if event == 'loading':
                    self.status_var.set(value)
                    continue
                if event == 'loaded':
                    self.index = value
                    self.search_button.configure(state='normal')
                    previous = self._source_keys.get(self.source_var.get())
                    self._source_keys = source_choices(value.entries)
                    self.source_box['values'] = ['全部来源', *self._source_keys]
                    self.source_var.set(next((name for name, key in self._source_keys.items()
                                              if key == previous), '全部来源'))
                    self.status_var.set(f'已载入 {len(value.entries)} 个元素；刷新可纳入新资料。集合复制的来源可能重复显示。\n' + '\n'.join(value.warnings[:2]))
                elif event == 'results':
                    self.hits, suggestions = value
                    self._show_suggestions(suggestions)
                    self._filter()
                    counts = {name: sum(hit.entry.kind in kinds for hit in self.hits) for name, kinds in
                              [('文字', {'text', 'paragraph_title', 'doc_title', 'list', 'notes', 'speaker_note', 'index', 'header', 'footer', 'ref_text', 'code', 'page_number', 'unknown'}), ('图片/图表', {'image', 'chart', 'shape', 'group'}), ('公式', {'equation'}), ('表格', {'table'})]}
                    self.status_var.set(f'共 {len(self.hits)} 项：' + ' · '.join(f'{k} {v}' for k, v in counts.items()) +
                                        f'。邻近/同页候选需核对；有 {len(self.index.warnings)} 项载入/源警告。')
                    if not self.hits:
                        self.status_var.set('没有直接或关联结果。' + ('上方近似标题词来自资料，可点选尝试；原查询未自动改变。' if suggestions else '可缩短关键词、检查OCR文字或放宽高级条件。没有结果不等于原书没有内容。'))
                else:
                    self.status_var.set('检索未完成：' + value)
        except queue.Empty:
            pass
        self._timer = self.after(100, self._poll)

    def _show_suggestions(self, items):
        for child in self.suggestions.winfo_children():
            child.destroy()
        ttk.Label(self.suggestions, text='关联词候选：').grid(row=0, column=0, sticky='w')
        for i, item in enumerate(items):
            text = item['term'] if len(item['term']) <= 16 else item['term'][:15] + '…'
            if item.get('reason', '').startswith('近似'):
                text += '（近似）'
            ttk.Button(self.suggestions, text=text, command=lambda term=item['term']: self._suggest(term)).grid(row=1+i//4, column=i%4, padx=(0, 6), pady=2, sticky='w')

    def _warnings(self):
        message = '\n\n'.join(self.index.warnings) if self.index and self.index.warnings else '暂无已记录的载入警告；这不代表OCR或多模态语义已经准确识别。'
        messagebox.showinfo('检索索引警告', message, parent=self)

    def _suggest(self, term):
        if self.advanced_conditions:
            from dataclasses import replace
            from tkinter import simpledialog
            action = simpledialog.askstring('添加关联词', '填写：必须 / 任一 / 排除（取消则不改变条件）', parent=self)
            keys = {'必须': 'required', '任一': 'any_of', '排除': 'excluded'}
            if action not in keys:
                return
            key = keys[action]
            self.advanced_conditions = replace(self.advanced_conditions, **{key: getattr(self.advanced_conditions, key) + ' ' + term})
            self._search()
            return
        self.query_var.set(term)
        self._search()

    def _advanced(self):
        if self.index is None:
            messagebox.showinfo('正在载入', '请等待索引载入完成。', parent=self)
            return
        from search_dialog import AdvancedDialog
        for child in self.winfo_children():
            if isinstance(child, AdvancedDialog):
                child.lift()
                child.focus_set()
                return
        AdvancedDialog(self)

    def _basic(self):
        self.advanced_conditions = None
        self._search()

    def _filter(self):
        kinds = {'文字': {'text', 'paragraph_title', 'doc_title', 'ref_text', 'list', 'notes', 'speaker_note', 'index', 'header', 'footer', 'page_number', 'unknown', 'code'},
                 '图片 / 图表': {'image', 'chart', 'shape', 'group'}, '公式': {'equation'}, '表格': {'table'}}.get(self.kind_var.get())
        label = self.source_var.get()
        key = self._source_keys.get(label)
        self.filtered = [hit for hit in self.hits if (label == '全部来源' or hit.entry.source_key == key) and
                         (kinds is None or hit.entry.kind in kinds) and
                         (not self.direct_only_var.get() or not hit.candidate)]
        self.offset = 0
        self._render()

    def _page(self, direction):
        self.offset = max(0, min(max(0, len(self.filtered)-1)//self.PAGE_SIZE*self.PAGE_SIZE, self.offset+direction*self.PAGE_SIZE))
        self._render()

    def _render(self):
        children = self.table.get_children()
        if children:
            self.table.delete(*children)
        self.rows.clear()
        self._clear_selection()
        for position, hit in enumerate(self.filtered[self.offset:self.offset+self.PAGE_SIZE]):
            key = str(position)
            entry = hit.entry
            self.rows[key] = hit
            self.table.insert('', 'end', iid=key, text=f'{hit_summary(hit, self.highlight_terms)} · {entry.source}',
                              values=(TYPE_META.get(entry.kind, (entry.kind, ''))[0], entry.page, hit.reason))
        self.page_var.set(f'{self.offset+1 if self.filtered else 0}–{min(len(self.filtered), self.offset+self.PAGE_SIZE)} / {len(self.filtered)}')
        self.previous_button.configure(state='normal' if self.offset else 'disabled')
        self.next_button.configure(state='normal' if self.offset+self.PAGE_SIZE < len(self.filtered) else 'disabled')

    def _clear_selection(self):
        self.selected_hit = None
        self._photo = None
        self.preview.delete('all')
        for button in (self.crop_button, self.original_button):
            button.configure(state='disabled')
        self._detail('单击结果查看；选择不会被鼠标悬停更换。图片可查看裁切与原页。')

    def _detail(self, text):
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', text)
        self.detail.tag_configure('match', background='#ead074', foreground='#111111')
        # Build an offset map so full-width letters and layout whitespace also highlight.
        mapped, offsets = [], []
        for position, char in enumerate(text):
            for folded in normalized(char):
                mapped.append(folded)
                offsets.append(position)
        haystack = ''.join(mapped)
        for term in self.highlight_terms:
            start = 0
            while term and (position := haystack.find(term, start)) >= 0:
                left, right = offsets[position], offsets[position + len(term)-1] + 1
                self.detail.tag_add('match', f'1.0+{left}c', f'1.0+{right}c')
                start = position + len(term)
        self.detail.configure(state='disabled')

    def _select(self, _event=None):
        selected = self.table.selection()
        if not selected or selected[0] not in self.rows:
            return
        self.selected_hit = hit = self.rows[selected[0]]
        entry = hit.entry
        context = self.index.context_for(entry) if self.index else []
        context_text = '\n\n同页上下文（位置邻近，不代表语义关系）：\n' + '\n'.join(
            f'[{other.element_id}] ' + (other.text or other.structure)[:600] for other in context) if context else ''
        self._detail(f'{entry.source}\n{entry.element_id} · 第{entry.page}页 · {hit.reason}\n' +
                     ('这是待核对的关联候选，不是已确认语义匹配。\n' if hit.candidate else '') +
                     '\n元素内容：\n' + ((entry.text + '\n' + entry.structure).strip() or '无可识别文字')[:3000] + '\n\n匹配依据：\n' + hit.evidence[:3000] + context_text)
        self.preview.delete('all')
        self._photo = None
        path = entry.crop if entry.crop and entry.crop.is_file() else entry.preview
        if path and path.is_file():
            try:
                with Image.open(path) as image:
                    image = image.convert('RGB')
                    image.thumbnail((max(80, self.preview.winfo_width()-12), max(80, self.preview.winfo_height()-12)))
                    self._photo = ImageTk.PhotoImage(image, master=self)
                self.preview.create_image(6, 6, anchor='nw', image=self._photo)
            except (OSError, ValueError):
                self.preview.create_text(12, 12, anchor='nw', text='图像无法预览，可核对原资料。', fill='white')
        for button, file in ((self.crop_button, entry.crop), (self.original_button, entry.preview)):
            button.configure(state='normal' if file and file.is_file() else 'disabled')

    def _open(self, field):
        if self.selected_hit:
            path = getattr(self.selected_hit.entry, field)
            if path and path.is_file():
                os.startfile(path)

    def destroy(self):
        self._closed = True
        self._generation += 1
        if self._timer is not None:
            self.after_cancel(self._timer)
        self._photo = None
        super().destroy()
