# 0.17.1 最终修复版 · Verification

[中文说明](../README.md) · [English README](../README.en.md) · [离线阅读与安装](offline.md)

2026-12-20 · Windows x64 · CPython 3.12.10 · Edge

## 复验方式

按 [安装说明](../README.md) 准备基础环境。在具有图形桌面的 Windows 会话中，从项目根目录运行以下命令。

```powershell
.\Start.cmd --check
.\Start.cmd --demo
.\runtime\appenv\Scripts\python.exe -I -X utf8 app\portable_runtime.py appenv --tests discover -s tests -v
```

基础环境共 138 项测试通过，包括 115 项原有测试和 [23 项新增回归测试](../tests/test_final_patch.py)。安装包使用项目固定的 14 个基础依赖，已用本地 wheelhouse 禁用软件源完成安装。内置示例检索 `droplets`，核对原页为第 2 页，编号 `P0002-E0003`。

## 修复清单

| 编号 | 复验场景与结果 |
| --- | --- |
| 1 | 复核末尾空白页会显示原页并清空旧选中项，无法误写前一页 |
| 2 | 保存前核对原始元素与校正视图指纹。旧窗口不能覆盖重新识别的元素或较新的修正 |
| 3 | 空白、截断、重复编号、错误页码和与校正记录不符的视图均被拒绝 |
| 4 | 追加来源时先验证完整候选快照。模拟损坏后旧指针仍可读，修复再试可以继续 |
| 5 | 首次生成 PDF 任务与续跑使用同一任务锁，阻止同时写入 |
| 6 | 在标注副本上统一旋转方向。0°、90°、180°、270° 文字样本与标注框位置相符 |
| 7 | 桌面版标记隐藏形状及组合子项。阅读器跳过隐藏文字，也能读取旧索引保留的隐藏属性 |
| 8 | CSV 引用全部字段，并为可能被解释为公式的值加文本前缀。原始提取值留在 PDF 单元格 JSON 或课件表格记录中 |
| 9 | OCR 结果出现重复、缺失或越界页码时不提交，不替换旧资料包 |
| 10 | 模拟主引擎退出成功但缺少结构文件，启用的备用引擎接手并生成可验证的资料包 |
| 11 | 集合在首个子任务开始前中断，续跑保留主、备用识别与表格设置，下载选项以当前选择为准 |
| 12 | 整页扫描背景与后续小插图使用不同的引用，续跑后可找到正确图片 |
| 13 | 首次写入页数前中断时，续跑从校验过的归档 PDF 恢复页数 |
| 14 | 数字检索不再匹配坐标、尺寸等元数据，表格中的数字可以检索 |
| 15 | 默认检索和书籍地图都使用校正视图。原始记录保留供核对 |
| 16 | 先暂存校正、导航与索引，校验后统一提交。模拟最后一步写入失败及回滚中断，重开后可恢复 |
| 17 | 集合检索汇总各来源警告，能定位到来源编号和已知的待核对页 |
| 18 | 课件按页记录元素顺序，旧索引按行顺序补足，远处图片只列为同页候选 |
| 19 | 高级检索共用同页证据，按排序位置确定最近的直接命中 |
| 20 | JSONL 按物理行读取，修正里有 U+2028 或 U+2029 也可以追加到集合 |
| 21 | 普通来源筛选按唯一标识区分同名资料，重名时显示路径 |
| 22 | 每页独立保存检查点，阶段结束时汇总清单。重启可复用已验证的页图 |

## 性能与使用边界

- **搜索。** 同一页放入 320 个交替排列的合成文字和图片元素，每隔一个元素命中。高级元素检索开启上下文，连续三次测量中位数从约 1,313 毫秒降至约 0.87 毫秒。测量范围是已载入索引的检索函数。
- **断点写入。** 每页 240 × 160 PDF 点、6 行相同文字，按 80 DPI 渲染，关闭表格、OCR 和资料包生成。600 页时清单及检查点累计写入从约 104.1 MB 降至 1.10 MB，单次总耗时从 4.34 秒降至 3.72 秒。240 页时写入从 16.89 MB 降至 0.44 MB，总耗时从 1.34 秒增至 1.52 秒。逐页落盘增加了文件数量，具体速度受磁盘、页面结构和系统负载影响。
- **兼容与分享。** 先用 v0.17.0 生成带人工修正的资料包和集合，再用新版检索和追加，原始元素文件未变。Edge 中使用合成资料检查了中英文、跨页选择、隐藏形状与组合、TXT 和 HTML 导出及重新打开、非法输入和 1240、390、320 像素视口。测试页面未向外部主机发起请求。
- **限制。** 本次实际解析了合成 PDF 与 PPTX XML。PowerPoint 渲染和 OCR 引擎利用模拟结果验证，不包含新一轮真实 Office、模型下载或 OCR 准确率测试。CSV 保护仅用于降低自动公式解释风险，表格软件的导入及再次保存方式会影响结果。需要保留原值时请使用原件或结构记录。

## English

The final patch passed 138 tests, including 23 new regressions. It prevents stale review edits and partial collection publication, checks OCR page identity, retains extraction settings on resume, aligns rotated PDF annotations and keeps corrected text consistent across search and the book map. Hidden slide shapes stay out of excerpts. CSV output marks formula-like values as text and preserves extracted cells separately.

A synthetic dense-page query took about 0.87 ms versus 1,313 ms previously, measured as the median of three runs on a loaded index. Aggregate checkpoint and manifest writes for a 600-page fixture fell from about 104.1 MB to 1.10 MB. Per-page files have a cost. A 240-page run took 1.52 seconds versus 1.34 seconds previously. Timings are specific to the fixtures and machine.

The tests included legacy jobs and collections, offline core setup, actual PDF rendering, PPTX XML extraction and Edge selection/export. This release used mocked Office rendering and OCR outputs. Results do not measure real-world OCR accuracy or guarantee every document layout.

## 历史记录 · 0.17.0

下列内容为旧版本当时的验证记录。The remaining notes describe earlier releases.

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
