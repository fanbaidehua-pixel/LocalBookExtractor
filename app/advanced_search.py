# SPDX-License-Identifier: AGPL-3.0-only
"""Local, explicit lexical conditions; no evaluation of executable query strings."""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field as data_field
from pathlib import Path

from material_search import Hit, VISUAL, normalized


def terms(value):
    # Quoted groups retain spaces; commas/newlines separate exact phrases in the UI.
    if value.count('"') % 2:
        raise ValueError('双引号未闭合')
    result = [part[1:-1] if part.startswith('"') else part
              for part in re.findall(r'"[^"]+"|[^\s,，]+', value)]
    if any(not normalized(part) for part in result):
        raise ValueError('关键词或短语不能为空')
    return result


class Expression:
    """NOT > AND > OR, adjacent terms imply AND; parentheses override precedence."""
    def __init__(self, value):
        if len(value) > 4000:
            raise ValueError('搜索表达式过长（上限4000字符）')
        if value.count('"') % 2:
            raise ValueError('双引号未闭合')
        self.tokens = re.findall(r'"[^"]+"|[()]|[^\s(),，]+', value)
        if len(self.tokens) > 200:
            raise ValueError('搜索条件过多（上限200项）')
        self.pos = 0
        self.positive = []
        self.tree = self._or() if self.tokens else None
        if self.pos != len(self.tokens):
            raise ValueError('多余括号或条件不完整')

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _or(self):
        node = self._and()
        while self.peek() == 'OR':
            self.pos += 1
            node = ('or', node, self._and())
        return node

    def _and(self):
        node = self._atom()
        while self.peek() not in (None, ')', 'OR'):
            if self.peek() == 'AND':
                self.pos += 1
            node = ('and', node, self._atom())
        return node

    def _atom(self):
        token = self.peek()
        self.pos += 1
        if token == 'NOT':
            return ('not', self._atom())
        if token == '(':
            node = self._or()
            if self.peek() != ')':
                raise ValueError('缺少右括号')
            self.pos += 1
            return node
        if token in (None, ')', 'AND', 'OR'):
            raise ValueError('运算符后缺少关键词')
        term = normalized(token[1:-1] if token.startswith('"') else token)
        if not term:
            raise ValueError('关键词或短语不能为空')
        return ('term', term)

    def matches(self, texts):
        def visit(node):
            if node is None:
                return True
            op = node[0]
            if op == 'term':
                return any(node[1] in text for text in texts)
            if op == 'not':
                return not visit(node[1])
            if op == 'and':
                return visit(node[1]) and visit(node[2])
            return visit(node[1]) or visit(node[2])
        return visit(self.tree)

    def positive_terms(self):
        def visit(node, negative=False):
            if not node:
                return []
            if node[0] == 'term':
                return [] if negative else [node[1]]
            if node[0] == 'not':
                return visit(node[1], not negative)
            return visit(node[1], negative) + visit(node[2], negative)
        return visit(self.tree)


@dataclass
class Conditions:
    required: str = ''
    any_of: str = ''
    excluded: str = ''
    phrase: str = ''
    expression: str = ''
    scope: str = 'element'
    field: str = 'all'
    radius: int = 3
    page_start: int = 0
    page_end: int = 0
    sources: list[str] = data_field(default_factory=list)
    kinds: list[str] = data_field(default_factory=list)
    include_context: bool = True

    def compile(self):
        if self.scope not in {'element', 'page', 'near'} or self.field not in {'all', 'text', 'structure'}:
            raise ValueError('未知匹配范围或字段')
        if not 1 <= self.radius <= 20 or self.page_start < 0 or self.page_end < 0:
            raise ValueError('页码需非负，邻近范围需为1–20个元素')
        if self.page_end and self.page_start > self.page_end:
            raise ValueError('起始页不能大于结束页')
        required = [normalized(t) for t in terms(self.required)]
        optional = [normalized(t) for t in terms(self.any_of)]
        excluded = [normalized(t) for t in terms(self.excluded)]
        phrases = [normalized(t.strip().strip('"')) for t in re.split(r'[,，\n]+', self.phrase) if normalized(t.strip().strip('"'))]
        expression = Expression(self.expression)
        positive = list(dict.fromkeys(required + optional + phrases + expression.positive_terms()))
        if not positive:
            raise ValueError('请至少填写一个正向关键词或精确短语，不能只填排除词')
        def matches(texts):
            present = lambda term: any(term in text for text in texts)
            return (all(present(t) for t in required + phrases) and
                    (not optional or any(present(t) for t in optional)) and
                    not any(present(t) for t in excluded) and expression.matches(texts))
        return matches, positive


def search(index, conditions):
    matches, positive = conditions.compile()
    negatives = [normalized(term) for term in terms(conditions.excluded)]
    expression_has_not = 'NOT' in Expression(conditions.expression).tokens
    def allowed(entry):
        return ((not conditions.sources or entry.source_key in conditions.sources) and
                (not conditions.page_start or entry.page >= conditions.page_start) and
                (not conditions.page_end or entry.page <= conditions.page_end))
    def texts(entry):
        # Keep separate elements/fields separate: phrases never bridge their boundaries.
        return ([index.direct_text[entry.key]] if conditions.field == 'text' else
                [index.structure_text[entry.key]] if conditions.field == 'structure' else
                [index.direct_text[entry.key], index.structure_text[entry.key]])
    hits = {}
    for page in index.by_page.values():
        page = [entry for entry in page if allowed(entry)]
        if not page:
            continue
        matched = []
        for i, entry in enumerate(page):
            unit = (page if conditions.scope == 'page' else
                    page[max(0, i-conditions.radius):i+conditions.radius+1] if conditions.scope == 'near' else [entry])
            if not matches([text for item in unit for text in texts(item)]):
                continue
            local = matches(texts(entry))
            anchor = any(term in text for term in positive for text in texts(entry))
            if not local and not anchor and entry.kind not in VISUAL:
                continue
            if not local and not anchor and not conditions.include_context:
                continue
            if not local and not anchor and entry.kind in VISUAL:
                reason, score = '范围内图片 / 公式 / 表格候选', 25
            elif not local:
                reason, score = '同页组合命中候选' if conditions.scope == 'page' else '邻近组合命中候选', 60
            else:
                reason, score = '元素条件直接命中', 100
            evidence_items = [item for item in unit if any(term in text for term in positive for text in texts(item))]
            evidence = '\n\n'.join(f'依据：{item.element_id}\n{item.text}\n{item.structure}' for item in evidence_items)
            hits[entry.key] = Hit(entry, reason, evidence, score, not local)
            matched.append(entry)
        if conditions.scope == 'element' and conditions.include_context and matched:
            for entry in page:
                if entry.kind not in VISUAL or entry.key in hits:
                    continue
                # Negative conditions must also hold on the candidate itself.
                if any(term in text for term in negatives for text in texts(entry)):
                    continue
                # An expression with NOT is not widened via context: avoid bypassing its exclusions.
                if expression_has_not:
                    continue
                anchor = min(matched, key=lambda item: abs(page.index(item)-page.index(entry)))
                near = abs(page.index(anchor)-page.index(entry)) <= conditions.radius
                hits[entry.key] = Hit(entry, '邻近正文候选' if near else '同页内容候选',
                                      f'依据：{anchor.element_id}\n{anchor.text}\n{anchor.structure}', 50 if near else 25, True)
    return sorted((hit for hit in hits.values() if not conditions.kinds or hit.entry.kind in conditions.kinds),
                  key=lambda hit: (-hit.score, hit.entry.source, hit.entry.page, hit.entry.order))


def load_presets(path):
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('搜索方案文件格式错误')
    return value


def save_preset(path, name, conditions):
    conditions.compile()
    name = name.strip()
    if not name or len(name) > 80:
        raise ValueError('方案名称需为1–80个字符')
    presets = load_presets(path)
    if name in presets:
        raise ValueError('同名方案已存在，请换一个名称以保留旧方案')
    presets[name] = asdict(conditions)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='search-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(presets, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
