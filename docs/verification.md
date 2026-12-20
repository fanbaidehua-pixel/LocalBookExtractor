# 0.16.0 验证记录 · Verification

[中文说明](../README.md) · [English README](../README.en.md)

2026-12-20 · Windows 11 x64 · CPython 3.12.10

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
