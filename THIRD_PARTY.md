# 许可与分发说明 · Licensing and distribution

## 本项目 · This project

Copyright © 2026 LocalBookExtractor contributors

LocalBookExtractor is free software. You may redistribute and modify the project under **version 3 only** of the GNU Affero General Public License as published by the Free Software Foundation. It is provided without warranty, including implied warranties of merchantability or fitness for a particular purpose. See [LICENSE](LICENSE) for the complete terms. SPDX identifier: `AGPL-3.0-only`.

本项目源码、文档及随仓库提供的项目资源在贡献者有权许可的范围内按 [GNU AGPL 第 3 版](LICENSE) 发布，不提供担保。保留许可和版权声明。再分发程序时请按许可提供对应源码。若发布经过修改且支持用户通过网络远程交互的版本，请关注第 13 条。程序许可不授予使用者重新发布教材、课件、第三方权重或其他受保护内容的权利。

The project includes a generated interface illustration at `app/assets/moon-wallpaper-v2.png`, made for this application with OpenAI image generation. Its provenance record is retained. The demo and test fixtures are synthetic. The Python ignore patterns are based on [GitHub's Python template](https://github.com/github/gitignore/blob/main/Python.gitignore), released under [CC0](https://github.com/github/gitignore/blob/main/LICENSE).

## 外部依赖 · External dependencies

安装器使用 pip 将软件包安装到本机虚拟环境。Git 仓库不包含这些软件包、Office 程序、编译后的可执行文件或模型权重。以下为主要直接依赖的来源与许可线索，不替代安装版本自带的完整许可和通知。

The following are the principal direct dependencies. They are installed separately, not vendored. Check the exact distribution, its license files and transitive dependencies before bundling anything.

| Component | Use | Applicable upstream information |
| --- | --- | --- |
| [CPython](https://docs.python.org/3/license.html) and Tcl/Tk | Windows runtime and UI | PSF license and bundled notices, [Tcl/Tk terms](https://www.tcl-lang.org/software/tcltk/license.html) |
| [PyMuPDF 1.28.2](https://pypi.org/project/PyMuPDF/1.28.2/) / MuPDF | PDF extraction, rendering and annotation | [Artifex dual licensing](https://artifex.com/licensing/). This source project follows the AGPL route. No commercial license is supplied |
| [Pillow 12.3.0](https://pypi.org/project/pillow/12.3.0/) | Image handling | MIT-CMU, see [Pillow license](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| [olefile 0.47](https://pypi.org/project/olefile/0.47/) and [oletools 0.60.2](https://pypi.org/project/oletools/0.60.2/) | Legacy Office preflight | BSD terms and package-specific notices |
| [pywin32 312](https://pypi.org/project/pywin32/312/) | PowerPoint COM bridge | PSF license as declared in package metadata. Office is a separately licensed product |
| [MinerU 4.0.10](https://pypi.org/project/mineru/4.0.10/) | Optional local parser, separate process | [MinerU Open Source License](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md), with additional conditions on commercial use above specified thresholds and attribution for online services |
| [mineru-llama-cpp](https://pypi.org/project/mineru-llama-cpp/0.1.2/), [mineru-vl-utils](https://pypi.org/project/mineru-vl-utils/2.0.5/) and [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) | MinerU runtime components | See each installed distribution and native dependency. No blanket redistribution grant is assumed |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR), [PaddleX](https://github.com/PaddlePaddle/PaddleX) and [PaddlePaddle](https://github.com/PaddlePaddle/Paddle) | Optional CPU fallback | Apache-2.0 for the upstream code. Separate model terms may apply |
| [Tokenizers](https://github.com/huggingface/tokenizers) and [Hugging Face Hub](https://github.com/huggingface/huggingface_hub) | Compatibility pins in the fallback environment | Apache-2.0, review the exact package files and notices |

### 模型和二次发布 · Models and repackaging

模型由用户按需获取，许可与引擎代码分开核对。请查看 [OpenDataLab](https://huggingface.co/opendatalab) 和 [PaddlePaddle](https://huggingface.co/PaddlePaddle) 对应模型页、权重来源、使用条件及通知。仓库没有授予任何额外的模型再分发权。

Weights are obtained separately. Check each model card, source, version and usage terms. If preparing an installer or portable distribution, inventory the actual binaries, native libraries, models, fonts and transitive dependencies. Include required notices, corresponding source and build instructions as applicable. The source-only notices here do not certify a future binary distribution.

To check a local installation, run `python -m pip inspect` with each environment's own interpreter. Inspect the corresponding `*.dist-info` files and upstream notices locally. Reports can contain local paths, so do not publish them unreviewed.
