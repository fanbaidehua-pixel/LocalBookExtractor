# 0.17.0 验证记录 · Verification

[中文说明](../README.md) · [English README](../README.en.md)

2026-12-20 · Windows 11 x64 · CPython 3.12.10

- 桌面回归共 115 项通过，覆盖轻量模式、原件保护、离线安装校验、幻灯片顺序、隐藏页和提取内容转义。The desktop suite passed 115 tests, including text extraction, preservation, wheelhouse integrity, hidden slides and safe text embedding.
- 用 Python 标准库直接读取合成的双页 PPTX，未调用 Office。另用带文字层的 PDF 和 PPTX 建立联合阅读页，包含 12 段，未嵌入测试讲者备注。The standard-library reader extracted four passages from a two-slide synthetic presentation. A mixed PDF and PPTX run produced 12 passages and omitted the test speaker note.
- Edge 离线浏览器测试覆盖 1240 × 900、390 × 844 和 320 × 720 窗口。核对中英文、搜索、跨页勾选、TXT 和 HTML 摘选、重新打开、错误输入和隐私字段。测试中未观察到 HTTP 或 HTTPS 请求。窗口模拟不能替代真机测试。Edge checks used three viewport sizes, both languages, pagination, selection, search, both export formats, reopening and invalid input. No HTTP or HTTPS request was observed. Physical phones were not tested.
- 在联网环境准备 14 个基础依赖 wheel，再在新的虚拟环境中禁用软件源和 pip 缓存、指向不可用代理安装通过。未切断操作系统网络。Prepared 14 core wheels and installed in a fresh environment with index access and pip cache disabled and an unreachable proxy. The machine stayed online.
- 仅验证本机环境。其他 Python 版本、macOS、Linux、不同 Office 实现及不同模型站点未逐一实测。Only the Windows configuration above was exercised. Other platforms, Python versions, Office implementations and model hosts are unverified.

## 上一版基线 · 0.16.0 baseline

| 检查 / Check | 结果 / Result |
| --- | --- |
| 干净副本 / Clean source checkout | 从待发布文件建立独立副本，未带入原环境、模型或用户数据。Ran Install.cmd, Start.cmd --check and Start.cmd --demo without OCR packages or weights |
| 示例 / Demo | 自制两页 PDF，检索 droplets，唯一直接命中在第 2 页。One direct result on page 2, element P0002-E0003 |
| 回归测试 / Regression suite | 106 tests passed in the core-only environment. Includes Tk UI behavior, extraction, resumption, source references, search and correction layers |
| PowerPoint COM | 实际转换两页合成 PPTX，检查中文标题、表格、讲者备注、预览和检索。Real desktop conversion of a two-slide fixture with a Chinese title, table and speaker note. Checked the package and page lookup |
| MinerU 4.0.10 | 单页纯图片 PDF，CPU 离线推理，4 个元素，20 项包内引用检查通过。Real CPU inference on a one-page image-only PDF. Four elements and 20 successful reference checks |
| PaddleOCR 3.7.0 | 模拟主引擎不可用，真实 CPU 备用识别，2 个元素，17 项引用通过。Simulated an unavailable primary engine, then ran real fallback inference on the same page. Two elements and 17 successful reference checks |

两个 OCR 引擎均识别出示例中的英文句子、体积和温度。元素数量不同，主要来自分段方式。备用结果会保留坐标复核提示。两次识别使用本机独立的模型副本，未测试从每个模型站点首次下载。测试用的扫描件和课件均为合成材料。

The two engines grouped lines differently. Both recovered the sentence, volume and temperature. The fallback marks coordinates for review. We used separately provisioned local weights, not first-time downloads from every model host. The OCR and slide fixtures were synthetic.

自动化测试中有些分支使用模拟模型结果、模拟办公软件转换、故障注入和临时目录。引用完整性只能说明文件之间的链接通过检查。以上结果不代表整本教材、中文 OCR、公式或表格的识别准确率，不代表全部 Windows 和 Office 版本都能运行。

Some regression tests use simulated engine results, mocked slide rendering, injected failures and temporary directories. Reference integrity is a file consistency check. These samples do not measure accuracy on full textbooks, Chinese OCR, formulas or tables, or certify other Windows and Office versions.
