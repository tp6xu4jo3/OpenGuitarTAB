# 第三方授權（Third-party licenses）

OpenGuitarTAB 自有部分（吉他 TAB 編輯器、曲庫、AI 編譜流程）的版權屬 tp6xu4jo3；下列第三方元件與模型各依其本身的條款使用。授權全文放在 [licenses/](licenses/) 資料夾，隨程式一起散布，也能在程式左下角「關於 → 授權」查看。

「內含」表示隨 OpenGuitarTAB.exe 一起散布；「AI 模組」表示使用者按「下載AI模組」後才從上游官方位置下載，或沿用使用者電腦上已安裝的版本，未經 OpenGuitarTAB 重新散布。

## 依發佈內容

### 內含（OpenGuitarTAB.exe 與 _internal 資料夾）

| 元件 | 版本 | 方式 | 授權 | 全文 |
| --- | --- | --- | --- | --- |
| Python 執行環境（含 OpenSSL、libffi、bzip2、XZ、zlib 等）與 Microsoft Visual C++ 執行階段 | 3.13.9 | 內含 | PSF-2.0；VC++ 依 Microsoft 可轉散發授權 | [Python.txt](licenses/Python.txt) |
| Microsoft Edge WebView2（SDK 與系統執行階段） | 隨 pywebview | 內含 SDK；執行階段用 Windows 內建 | Microsoft 授權 | [WebView2-LICENSE.txt](licenses/WebView2-LICENSE.txt)、[WebView2-NOTICE.txt](licenses/WebView2-NOTICE.txt) |
| PyInstaller 啟動程式 | 6.22.3 | 內含 | GPL-2.0 加啟動程式例外條款 | [PyInstaller 授權](https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt) |
| Python 套件 33 個：pywebview、pythonnet、FastAPI、Starlette、Uvicorn、Pydantic、NumPy、SciPy、mido、soundfile 等 | 見全文 | 內含 | MIT、BSD、Apache-2.0、PSF-2.0 等寬鬆授權 | [Python-packages.txt](licenses/Python-packages.txt)、[Apache-2.0.txt](licenses/Apache-2.0.txt) |
| libsndfile（動態連結，未修改） | 隨 soundfile 0.14.0 | 內含 | LGPL-2.1-or-later | [libsndfile-LGPL-2.1.txt](licenses/libsndfile-LGPL-2.1.txt) |

### AI 模組（按「下載AI模組」後取得）

| 元件 | 版本 | 方式 | 授權 | 全文 |
| --- | --- | --- | --- | --- |
| Python 免安裝版與 pip | 3.13.9 | AI 模組 | PSF-2.0；pip 為 MIT | [Python.txt](licenses/Python.txt) |
| PyTorch（GPU 版內附 NVIDIA CUDA 執行階段） | 2.14.1 | AI 模組 | BSD-3-Clause；NVIDIA 元件依 NVIDIA 授權 | [PyTorch 授權](https://github.com/pytorch/pytorch/blob/main/LICENSE)、[NVIDIA 授權](https://docs.nvidia.com/cuda/eula/index.html) |
| 轉譜套件：librosa、piano_transcription_inference、beat_this 及其相依套件（numba、scikit-learn 等） | 見 requirements-ai.txt | AI 模組 | ISC、MIT、BSD、Apache-2.0；soxr 為 LGPL-2.1 | [MIT.txt](licenses/MIT.txt)、[librosa](https://github.com/librosa/librosa/blob/main/LICENSE.md)、[beat_this](https://github.com/CPJKU/beat_this/blob/main/LICENSE) |
| 鋼琴轉譜模型（Qiuqiang Kong 等，High-resolution Piano Transcription with Pedals，Zenodo 4034264） | piano.pth | AI 模組 | CC-BY-4.0 | [CC-BY-4.0.txt](licenses/CC-BY-4.0.txt)、[Zenodo](https://zenodo.org/records/4034264) |
| 節拍模型（Foscarin、Schlüter、Widmer，Beat This!，JKU Linz） | final0 | AI 模組 | MIT（隨 beat_this 發佈） | [beat_this](https://github.com/CPJKU/beat_this) |
| FFmpeg（gyan.dev essentials；電腦已有時直接使用） | 最新版 | AI 模組 | GPL-3.0 | [GPL-3.0.txt](licenses/GPL-3.0.txt)、[FFmpeg 授權](https://ffmpeg.org/legal.html) |

## GPL / LGPL 元件

OpenGuitarTAB 未修改這些元件，且以動態連結或獨立程序使用，自有程式碼不與其靜態連結。原始碼：[libsndfile](https://github.com/libsndfile/libsndfile)、[FFmpeg](https://ffmpeg.org/download.html)、[libsoxr](https://sourceforge.net/projects/soxr/)、[PyInstaller](https://github.com/pyinstaller/pyinstaller)。

## 說明

本文件依實際散布的檔案與各元件官方授權整理，法律問題仍需專業確認。若發現遺漏或錯誤，歡迎到 [GitHub](https://github.com/tp6xu4jo3/OpenGuitarTAB/issues) 回報。
