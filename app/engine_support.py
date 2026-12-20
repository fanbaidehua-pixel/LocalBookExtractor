# SPDX-License-Identifier: AGPL-3.0-only
"""Honest progress and diagnostic helpers; no guessed completion."""
import json
import re
from pathlib import Path


def paddle_progress(chunk, total):
    indices = [int(value) for value in re.findall(r"['\"]page_index['\"]\s*:\s*(\d+)", chunk)]
    counts = [int(value) for value in re.findall(r"['\"]page_count['\"]\s*:\s*(\d+)", chunk)]
    total = max(counts or [total])
    if indices and total > 0:
        completed = min(total, max(indices)+1)
        return completed, total
    return None


def failure_reason(text):
    lower = text.lower()
    if 'offline mode' in lower or 'hf_hub_offline' in lower or '已禁止下载模型' in text:
        return '模型访问被离线设置限制；检查本次网络选项和模型来源。'
    if ('not ready' in lower or 'missing' in lower or 'not found' in lower) and ('model' in lower or '模型' in text):
        return '本地模型不完整或缺少文件；允许下载时仍需确认模型站点可访问。'
    if any(term in lower for term in ('cannot reach', 'connectionerror', 'connection refused', 'timed out', 'sslerror', 'name resolution')):
        return '模型站点访问失败；电脑联网不保证该站点可达，请核对网络或使用完整本地模型。'
    return '识别进程异常退出；保真原件保留，请查看该引擎日志。'


def read_failure(log):
    with Path(log).open('rb') as stream:
        stream.seek(max(0, Path(log).stat().st_size-16000))
        return failure_reason(stream.read().decode('utf-8', errors='replace'))
