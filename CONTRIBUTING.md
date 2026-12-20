# 参与贡献 · Contributing

欢迎提交可复现的问题、改进测试、校正说明或完善界面。若准备大改解析格式或更换引擎，请先说明对旧任务、资料包和人工复核记录的影响。

We welcome reproducible issues, tests, documentation and UI improvements. Discuss changes to output schemas or OCR engines first. Explain how existing jobs, packages and manual corrections will behave.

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
