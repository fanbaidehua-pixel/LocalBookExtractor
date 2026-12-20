# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit apply-only advanced search editor, separate from the results window."""
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from dataclasses import asdict

from advanced_search import Conditions, load_presets, save_preset
from config import PROJECT_ROOT

KIND_GROUPS = {
    '文字 / 备注': {'text', 'paragraph_title', 'doc_title', 'ref_text', 'list', 'notes', 'speaker_note', 'index', 'header', 'footer', 'page_number', 'unknown', 'code'},
    '图片 / 图表': {'image', 'chart', 'shape', 'group'}, '公式': {'equation'}, '表格': {'table'}}


class AdvancedDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.owner = parent
        self.title('高级搜索 · 条件叠加')
        self.geometry('820x690')
        self.minsize(780, 650)
        self.configure(bg='#0c1220')
        self.transient(parent)
        self.preset_path = PROJECT_ROOT / 'data' / 'search_presets.json'
        panel = ttk.Frame(self, padding=16)
        panel.pack(fill='both', expand=True)
        panel.columnconfigure(1, weight=1)
        self.vars = {}
        labels = [('required', '必须全部包含'), ('any_of', '至少包含一个'), ('excluded', '排除词'),
                  ('phrase', '精确短语（逗号分隔）'), ('expression', '可选高级表达式')]
        for row, (key, label) in enumerate(labels):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky='w', pady=4)
            self.vars[key] = tk.StringVar()
            ttk.Entry(panel, textvariable=self.vars[key]).grid(row=row, column=1, sticky='ew', pady=4)
        ttk.Label(panel, text='关键词用空格/逗号分隔；短语按文字连续匹配（忽略排版空白）。\n表达式：(精馏 OR 蒸馏) AND 回流比 NOT 萃取；优先级 NOT > AND > OR。',
                  wraplength=740).grid(row=5, column=0, columnspan=2, sticky='w', pady=6)
        options = ttk.Frame(panel)
        options.grid(row=6, column=0, columnspan=2, sticky='ew')
        self.scope_var = tk.StringVar()
        self.field_var = tk.StringVar()
        self.scope_names = {'同一元素': 'element', '同一页': 'page', '邻近元素': 'near'}
        self.field_names = {'全部文字字段': 'all', '正文 / 图注': 'text', '公式 / 表格 / 结构': 'structure'}
        for label, var, values in [('范围', self.scope_var, self.scope_names), ('字段', self.field_var, self.field_names)]:
            ttk.Label(options, text=label).pack(side='left', padx=(0, 4))
            ttk.Combobox(options, textvariable=var, values=list(values), state='readonly', width=20).pack(side='left', padx=(0, 12))
        ranges = ttk.Frame(panel)
        ranges.grid(row=7, column=0, columnspan=2, sticky='w', pady=8)
        for key, label in [('page_start', '起始页'), ('page_end', '结束页'), ('radius', '邻近前后元素数')]:
            ttk.Label(ranges, text=label).pack(side='left')
            self.vars[key] = tk.StringVar()
            ttk.Entry(ranges, textvariable=self.vars[key], width=6).pack(side='left', padx=(4, 12))
        ttk.Label(panel, text='页码是PDF文件页 / PPT幻灯片序号；0或留空表示不限。来源和类型不选表示全部。').grid(row=8, column=0, columnspan=2, sticky='w')
        choices = ttk.Frame(panel)
        choices.grid(row=9, column=0, columnspan=2, sticky='nsew', pady=8)
        choices.columnconfigure(0, weight=1)
        choices.columnconfigure(1, weight=1)
        choices.rowconfigure(1, weight=1)
        ttk.Label(choices, text='来源多选（单击切换）').grid(row=0, column=0, sticky='w')
        ttk.Label(choices, text='内容类型多选').grid(row=0, column=1, sticky='w')
        source_frame = ttk.Frame(choices)
        source_frame.grid(row=1, column=0, sticky='nsew', padx=(0, 12))
        self.source_list = tk.Listbox(source_frame, height=6, selectmode='multiple', exportselection=False,
                                     bg='#151f33', fg='#e7edf8', selectbackground='#3978f6')
        scrollbar = ttk.Scrollbar(source_frame, command=self.source_list.yview)
        self.source_list.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.source_list.pack(side='left', fill='both', expand=True)
        names = {entry.source_key: entry.source for entry in parent.index.entries}
        self.source_keys = sorted(names, key=lambda key: (names[key], key))
        for key in self.source_keys:
            # Full path distinguishes identical titles and copied sources.
            self.source_list.insert('end', names[key] + ' · ' + key)
        self.kind_list = tk.Listbox(choices, height=6, selectmode='multiple', exportselection=False,
                                   bg='#151f33', fg='#e7edf8', selectbackground='#3978f6')
        self.kind_list.grid(row=1, column=1, sticky='nsew')
        for name in KIND_GROUPS:
            self.kind_list.insert('end', name)
        panel.rowconfigure(9, weight=1)
        self.context_var = tk.BooleanVar()
        ttk.Checkbutton(panel, text='附带范围内图片 / 公式 / 表格候选（不代表语义已确认）', variable=self.context_var).grid(row=10, column=0, columnspan=2, sticky='w')
        presets = ttk.Frame(panel)
        presets.grid(row=11, column=0, columnspan=2, sticky='ew', pady=10)
        self.preset_var = tk.StringVar()
        self.preset_box = ttk.Combobox(presets, textvariable=self.preset_var, state='readonly', width=25)
        self.preset_box.pack(side='left')
        ttk.Button(presets, text='载入方案', command=self.load).pack(side='left', padx=6)
        ttk.Button(presets, text='另存方案', command=self.save).pack(side='left')
        ttk.Button(presets, text='清空条件', command=lambda: self.fill(Conditions())).pack(side='right')
        buttons = ttk.Frame(panel)
        buttons.grid(row=12, column=0, columnspan=2, sticky='e')
        ttk.Button(buttons, text='取消', command=self.destroy).pack(side='left', padx=8)
        ttk.Button(buttons, text='应用并检索', command=self.apply).pack(side='left')
        current = parent.advanced_conditions or Conditions(required=parent.query_var.get(), include_context=parent.context_var.get())
        self.fill(current)
        self.refresh_presets()

    def fill(self, value):
        for key, var in self.vars.items():
            var.set(str(getattr(value, key)))
        self.scope_var.set(next(name for name, code in self.scope_names.items() if code == value.scope))
        self.field_var.set(next(name for name, code in self.field_names.items() if code == value.field))
        self.context_var.set(value.include_context)
        self.source_list.selection_clear(0, 'end')
        self.kind_list.selection_clear(0, 'end')
        for i, key in enumerate(self.source_keys):
            if key in value.sources:
                self.source_list.selection_set(i)
        for i, kinds in enumerate(KIND_GROUPS.values()):
            if kinds.intersection(value.kinds):
                self.kind_list.selection_set(i)

    def read(self):
        values = {key: var.get() for key, var in self.vars.items()}
        for key in ('page_start', 'page_end', 'radius'):
            try:
                values[key] = int(values[key] or (3 if key == 'radius' else 0))
            except ValueError:
                raise ValueError('页码和邻近范围必须填写整数')
        result = Conditions(**values, scope=self.scope_names[self.scope_var.get()], field=self.field_names[self.field_var.get()],
                            sources=[self.source_keys[i] for i in self.source_list.curselection()],
                            kinds=sorted({kind for i in self.kind_list.curselection() for kind in list(KIND_GROUPS.values())[i]}),
                            include_context=self.context_var.get())
        result.compile()
        return result

    def refresh_presets(self):
        try:
            self.presets = load_presets(self.preset_path)
            self.preset_box['values'] = sorted(self.presets)
        except (OSError, ValueError) as exc:
            self.presets = {}
            messagebox.showerror('方案读取失败', str(exc), parent=self)

    def load(self):
        try:
            value = Conditions(**self.presets[self.preset_var.get()])
            value.compile()
            missing = set(value.sources) - set(self.source_keys)
            if missing:
                raise ValueError('方案有来源未载入，请先载入这些资料；不会自动扩大为全部来源')
            self.fill(value)
        except (KeyError, TypeError, ValueError) as exc:
            messagebox.showerror('方案未载入', str(exc), parent=self)

    def save(self):
        try:
            value = self.read()
            name = simpledialog.askstring('保存搜索条件', '方案名称（保存条件，不保存旧结果）：', parent=self)
            if name is not None:
                save_preset(self.preset_path, name, value)
                self.refresh_presets()
                self.preset_var.set(name.strip())
        except (OSError, ValueError) as exc:
            messagebox.showerror('方案未保存', str(exc), parent=self)

    def apply(self):
        try:
            value = self.read()
        except ValueError as exc:
            messagebox.showerror('条件未应用', str(exc), parent=self)
            return
        self.owner.advanced_conditions = value
        self.owner.source_var.set('全部来源')
        self.owner.kind_var.set('全部类型')
        self.owner.context_var.set(value.include_context)
        self.owner._search()
        self.destroy()
