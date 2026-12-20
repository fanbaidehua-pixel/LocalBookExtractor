# 如何接手维护 · Maintaining a fork

v0.17.1 是最终修复版，原作者已停止维护。请直接 Fork，保留许可和署名，说明你的改动与日期，自行发布修复或译本。不需要等待原仓库审核。请在分支首页标明维护人和反馈渠道，不要暗示原作者为分支提供支持。

v0.17.1 is the final patch. The original author has ended maintenance. Fork it, keep attribution and license notices, mark changes and dates, and maintain your own releases. No upstream review is expected. State who maintains your fork and where users can get support.

[22 项修复与验证记录 · Final regression results](docs/verification.md)

## 从哪里读代码 · Code map

| 入口 / Area | 文件 / Files |
| --- | --- |
| 轻量阅读与分享 / Standalone reading and selection | [read.py](read.py), [Reader.html](Reader.html) |
| 安装和隔离 / Installer and environments | [install.py](install.py), [app/portable_runtime.py](app/portable_runtime.py) |
| 窗口与处理流程 / UI and jobs | [app/main.py](app/main.py), [app/pipeline.py](app/pipeline.py) |
| 记录、校正与回滚 / Records and recovery | [app/record_io.py](app/record_io.py), [app/review_commit.py](app/review_commit.py) |
| PDF 与课件 / Extraction | [app/native_package.py](app/native_package.py), [app/ai_package.py](app/ai_package.py), [app/presentation_package.py](app/presentation_package.py) |
| 搜索、校对和合并 / Search, corrections, collections | [app/material_search.py](app/material_search.py), [app/book_review.py](app/book_review.py), [app/material_collection.py](app/material_collection.py) |

保留版本标签和一份可运行的源码。升级依赖后请先在新目录重建环境，再用自制材料复测。为旧资料包增加字段时，请让缺少新字段的历史文件仍可读取。更新 `Reader.html` 时保留空数据槽与本地脚本，嵌入用户内容必须转义。

Keep a known working source snapshot. Rebuild in a fresh directory after dependency changes and test with synthetic documents. Preserve backward compatibility when adding fields to a package. Keep the empty data slot in `Reader.html`, escape embedded content, and avoid external scripts.

## 复现与测试 · Reproduce and test

使用 [中文安装说明](README.md) 或 [English setup](README.en.md)。无需模型就能执行以下检查。Tk 测试需要可用的 Windows 交互桌面。

Run in an interactive Windows session after installing the core environment. No model weights are required.

```powershell
.\Start.cmd --check
.\Start.cmd --demo
.\runtime\appenv\Scripts\python.exe -I -X utf8 app\portable_runtime.py appenv --tests discover -s tests -v
```

- 提供 Windows、Python、应用版本、选用引擎、预期与实际结果。注明测试使用了真实引擎还是模拟输出。
- Use a minimal, self-authored fixture. Report the OS, Python and app versions, mode, expected result and observed result. Distinguish actual inference from mocked results.
- 保留原件、稳定编号、来源标记和中断恢复。对于猜测的图注或页码，请保持候选标记。
- Keep originals, identifiers, provenance and checkpoints intact. Keep inferred captions and page labels marked as candidates.

## 提交前 · Before submitting

只暂存需要的文件，使用 `git diff --cached --stat` 和 `git diff --cached --check` 检查。不要提交真实教材、截图中的隐私信息、输出包、缓存、密钥、模型、原始日志或个人配置。涉及个人信息时先用虚构内容重现，不要公开原始材料。

Stage files explicitly and review the staged diff. Exclude books, private screenshots, packages, caches, keys, weights, raw logs and machine configuration. Use synthetic content to reproduce private cases. Check the email attached to your commits before pushing.

请确保你有权以本仓库的 [AGPL-3.0-only](LICENSE) 许可提交改动，并保留相关第三方声明。Please submit only contributions you can license under this project's terms and keep applicable third-party notices.
