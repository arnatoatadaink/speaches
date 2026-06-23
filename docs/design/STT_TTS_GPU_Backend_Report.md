

**STT/TTS C++ ライブラリ**

**GPU バックエンド対応・OS/デバイス別制限**

技術調査レポート

2026年6月

## **凡例**

| 記号 | 意味 |
| ----- | :---- |
| ○ | 対応・推奨 |
| △ | 条件付き対応・非推奨・実験的 |
| × | 非対応・サポート外 |

# **1\. ライブラリ概要とGPUバックエンド対応**

STT/TTS向けC++ライブラリの主要実装とGPUバックエンドの対応状況です。

| ライブラリ | 用途 | CUDA | Vulkan | ROCm/HIP | SYCL/OpenCL | 備考 |
| :---- | ----- | ----- | ----- | ----- | ----- | :---- |
| **whisper.cpp** | STT | ○ | ○ | ○ (HIP) | ○ (SYCL) | GGMLベース、主力STT |
| **sherpa-onnx** | STT/TTS | ○ \*1 | △ \*2 | ○ \*3 | ○ \*4 | ONNX Runtime経由で柔軟 |
| **CrispASR** | STT/TTS | ○ | ○ | △ | △ | whisper.cppフォーク、26 ASR / 9 TTS |
| **piper** | TTS | × | × | × | × | CPU/ONNX特化、GPU非対応 |
| **kokoro.cpp** | TTS | ○ | ○ | △ | × | GGMLベース、whisper.cppと同系統 |
| **llama.cpp** | TTS\*5 | ○ | ○ | ○ | ○ | LLMベースTTSモデル実行用 |

*※ \*1 sherpa-onnxのCUDA対応はONNX Runtime CUDAExecutionProvider経由*

*※ \*2 Vulkan対応はONNX RuntimeのDMLProvider（Windows）またはVulkanEP経由で限定的*

*※ \*3 ROCm対応はMIGraphX ExecutionProvider経由（ROCm 7.1以降推奨）*

*※ \*4 SYCL/OpenCL対応はOpenVINO ExecutionProvider経由*

*※ \*5 llama.cppはOrpheus TTS・Kokoro等のLLMベースTTSモデルの実行基盤として使用*

# **2\. OS別対応制限**

各ライブラリのOS（プラットフォーム）ごとの対応状況と制限事項です。

| ライブラリ / OS | Windows | Linux | macOS | Android/iOS | 注意点 |
| :---- | ----- | ----- | ----- | ----- | :---- |
| **whisper.cpp** | ○ \*A | ○ | ○ (Metal) | ○ (ARM) | Windowsでの ROCm は離散GPU限定 \*A |
| **sherpa-onnx** | ○ | ○ | ○ | ○ | 全プラットフォームで公式バイナリあり |
| **CrispASR** | ○ | ○ | ○ | △ | Flutterアプリ経由でモバイル対応 |
| **piper** | ○ | ○ | ○ | △ | 組み込みはCPU推論のみ |
| **kokoro.cpp** | ○ | ○ | ○ | × | モバイルは未対応 |
| **llama.cpp (TTS)** | ○ | ○ | ○ | ○ (ARM) | iOSはMetal、AndroidはVulkan |

*※ \*A Windows では ROCm は公式に離散GPU（Radeon RX / PRO シリーズ）のみサポート。Ryzen AI等のAPUはWindows上でROCm非対応。*

## **2-1. Windows固有の注意点**

* ROCmは離散GPUのみ対応（APU / iGPUは原則Windows非対応）

* CUDA Toolkit のインストールが必要（数GBの追加DL）

* Vulkanはドライバに含まれるため最も導入が簡単

* whisper.cpp の ROCm/HIP は Windows でビルドは可能だが AMD APU では動作しない

## **2-2. Linux固有の注意点**

* ROCmのサポートが最も充実（AMD APUも一部対応）

* Ubuntu 22.04/24.04 \+ ROCm 6.x/7.x が推奨環境

* AMD RX 6600 等の旧世代GPUは HSA\_OVERRIDE\_GFX\_VERSION の設定が必要な場合あり

* SYCLバックエンドはIntel OneAPI Toolkitが必要

## **2-3. macOS固有の注意点**

* CUDA・ROCm・Vulkan はすべて非対応

* Metal が唯一のGPUアクセラレーションパス

* whisper.cpp は Metal バックエンドで Apple M系チップで非常に高速

* sherpa-onnx はmacOS向け公式バイナリあり（CPU推論）

## **2-4. モバイル（Android/iOS）**

* sherpa-onnx が最も充実したモバイル対応（公式APK・XCFramework）

* AndroidはVulkan、iOSはMetal経由でGPU利用可能

* whisper.cpp はARMビルド可能だが GPU対応は限定的

# **3\. デバイス（GPU）別バックエンド制限**

GPU/デバイスごとに使用可能なバックエンドと制限を示します。

| デバイス / GPU | CUDA | Vulkan | ROCm/HIP | Metal | 制限・注意 |
| :---- | ----- | ----- | ----- | ----- | :---- |
| **NVIDIA 離散GPU** | ○ 最速 | ○ CUDA比70-90% | × | × | CUDAが最高速。Vulkanは近い性能 |
| **AMD 離散GPU (gfx1100+)** | × | ○ | ○ 推奨 | × | ROCm は gfx1100以降が安定 \*B |
| **AMD 離散GPU (旧世代)** | × | ○ 推奨 | △ 非公式 | × | RX 580等は ROCm 非対応、Vulkanで代替 |
| **AMD APU (Windows)** | × | ○ 推奨 \*C | × \*C | × | Windows APU では ROCm 未サポート \*C |
| **AMD APU (Linux)** | × | ○ | ○ | × | Linux では ROCm APU 対応あり |
| **Intel GPU (Arc等)** | × | ○ | × | × | VulkanまたはSYCL/oneAPI |
| **Intel 内蔵GPU** | × | ○ 限定的 | × | × | Vulkanドライバ必要、性能低め |
| **Apple M シリーズ** | × | × | × | ○ 高速 | Metal が唯一の GPU パス |
| **ARM Mali (Android等)** | × | ○ | × | × | Vulkanのみ、sherpa-onnx推奨 |

*※ \*B ROCm の公式サポートGPUアーキテクチャ：gfx1100（RX 7900 XTX）、gfx1101（RX 7800 XT）、gfx1201（RX 9070 XT）等。RX 580等 Polaris世代は ROCm 非対応でVulkanを使用。*

*※ \*C Ollama公式ドキュメントより：Windows ROCm は Radeon RX / PRO 離散GPUのみサポート。Ryzen AI 9 HX 370 等のAPUはWindows ROCm対象外。環境変数 OLLAMA\_VULKAN=1 でVulkanに切替可能。*

## **3-1. NVIDIA GPU**

* CUDA が最速（RTX 4070でWhisper Large-v3をリアルタイム以下で処理）

* Vulkan は CUDA 比 70〜90% の性能で、CUDAインストール不要のため一般向けアプリに有利

* CUDA\_VISIBLE\_DEVICES 環境変数でデバイス番号を指定

## **3-2. AMD GPU**

* gfx1100+ （RDNA3以降）では ROCm が推奨、性能も高い

* 旧世代（Polaris等）は ROCm 非対応、Vulkan で代替

* Windows APU は ROCm 非対応、Vulkan 一択（OLLAMA\_VULKAN=1 等）

* Linux APU は ROCm 対応あり（HSA\_OVERRIDE\_GFX\_VERSION 設定が必要な場合あり）

* HIP\_VISIBLE\_DEVICES 環境変数でROCmデバイス番号を指定

## **3-3. Intel GPU**

* Vulkan でのアクセラレーションが実用的な選択肢

* SYCL/oneAPI を使用する場合は Intel oneAPI Toolkit が必要

* sherpa-onnx \+ OpenVINO ExecutionProvider も選択肢

# **4\. ビルドフラグと実行時指定**

## **4-1. ビルド時CMakeフラグ（whisper.cpp / llama.cpp系）**

| バックエンド | whisper.cpp CMakeフラグ | sherpa-onnx EPプロバイダー | 備考 |
| :---- | :---- | :---- | :---- |
| **CUDA** | \-DGGML\_CUDA=1-DCMAKE\_CUDA\_ARCHITECTURES=86 | OrtSessionOptionsAppendExecutionProvider\_CUDA() | NVIDIA GPU専用 |
| **Vulkan** | \-DGGML\_VULKAN=ON | （ONNX未対応）\*6 | クロスベンダー、推奨汎用バックエンド |
| **ROCm/HIP** | \-DGGML\_HIP=ON-DGPU\_TARGETS=gfx1100 | OrtSessionOptionsAppendExecutionProvider\_MIGraphX() | ROCm 7.1+ はMIGraphX EP推奨 |
| **SYCL** | \-DGGML\_SYCL=ON | OrtSessionOptionsAppendExecutionProvider\_OpenVINO() | Intel GPU向け |
| **Metal** | \-DGGML\_METAL=ON | （macOS自動） | macOS / Apple Silicon専用 |
| **OpenBLAS** | \-DGGML\_BLAS=ON | （CPU推論） | CPU強化、GPU非使用時の高速化 |

*※ \*6 ONNX RuntimeにはVulkan EPは現時点で存在しない。Windows AMD環境ではDML（DirectML）EPがVulkan代替として使用できる。*

## **4-2. 実行時バックエンド指定方法**

LLMと同様に実行時にバックエンドを指定したい場合の手段を示します。

| ライブラリ | 実行時指定方法 | コマンド例 | 備考 |
| :---- | :---- | :---- | :---- |
| **whisper.cpp** | 環境変数でデバイス番号選択 | CUDA\_VISIBLE\_DEVICES=0 ./whisper-cliHIP\_VISIBLE\_DEVICES=0 ./whisper-cliGGML\_VK\_VISIBLE\_DEVICES=0 ./whisper-cli | バックエンド自体はビルド時固定 |
| **sherpa-onnx** | C++ API / Python APIで指定 | OrtSessionOptionsAppendExecutionProvider\_CUDA(opts, 0)OrtSessionOptionsAppendExecutionProvider\_MIGraphX(opts, 0\) | LLMに最も近い柔軟な実行時指定 |
| **CrispASR** | CLIフラグで指定 | \--backend whisper--backend parakeet--tts kokoro | \--backend で ASR/TTS エンジン選択 |
| **llama.cpp系** | CLIオプション | \-ngl 35 (GPU層数)--device cuda0--device vulkan0 | LLMと全く同じ形式で指定可能 |

## **4-3. sherpa-onnxによる実行時指定コード例（C++）**

// CUDA を指定OrtSessionOptions\* opts;OrtSessionOptionsAppendExecutionProvider\_CUDA(opts, 0 /\*device\_id\*/);// ROCm（MIGraphX）を指定OrtSessionOptionsAppendExecutionProvider\_MIGraphX(opts, 0);// DirectML（Windows AMD/Intel）を指定OrtSessionOptionsAppendExecutionProvider\_DML(opts, 0);

# **5\. 環境別推奨構成サマリー**

GPU/OS環境ごとの推奨バックエンドとライブラリを一覧化したクイックリファレンスです。

| 使用GPU / OS | 推奨バックエンド | 推奨ライブラリ |
| :---- | ----- | :---- |
| **NVIDIA (Windows/Linux)** | **CUDA** | whisper.cpp (-DGGML\_CUDA=1) / CrispASR |
| **NVIDIA (Vulkan優先)** | **Vulkan** | whisper.cpp (-DGGML\_VULKAN=ON) — CUDAの70-90%性能でセットアップ簡単 |
| **AMD 離散GPU gfx1100+ (Linux)** | **ROCm/HIP** | whisper.cpp (-DGGML\_HIP=ON) / sherpa-onnx (MIGraphX EP) |
| **AMD 旧世代 / APU (Windows)** | **Vulkan** | whisper.cpp (-DGGML\_VULKAN=ON) — ROCm非対応のためVulkan唯一の選択 |
| **AMD APU (Linux)** | **ROCm or Vulkan** | whisper.cpp どちらも可、ROCmが高性能 |
| **Intel Arc / 内蔵GPU** | **Vulkan / SYCL** | whisper.cpp (-DGGML\_VULKAN=ON) / sherpa-onnx (OpenVINO EP) |
| **Apple M系 (macOS)** | **Metal** | whisper.cpp (-DGGML\_METAL=ON) — 自動有効 |
| **Android / iOS** | **Vulkan / Metal** | sherpa-onnx (全プラットフォーム公式バイナリ) |
| **CPU only / 組み込み** | **OpenBLAS** | piper / sherpa-onnx / whisper.cpp (CPU) |

# **6\. 補足・制限事項まとめ**

## **6-1. 汎用性の高いアプローチ**

* Vulkan はクロスベンダーで最も汎用的。NVIDIA・AMD・Intel・ARM Mali 全てで動作

* sherpa-onnx \+ ONNX Runtime は実行時プロバイダー切り替えが可能で LLM に最も近い設計

* CrispASR の \--backend フラグは ASR/TTS エンジンの選択のみ（GPU種別は環境変数で制御）

## **6-2. 既知の非対応・制限**

* faster-whisper（Python）: ROCm バックエンド非対応、CTranslate2 が CUDA/CPU のみ

* piper: GPU 加速なし、CPU/ONNX 専用

* whisper.cpp ROCm on Windows: AMD APU は Windows 上で非対応（公式）

* ONNX Runtime: Vulkan EP は現時点で存在しない（DirectML で代替）

* kokoro.cpp: モバイル（Android/iOS）未対応

## **6-3. パフォーマンス参考値（Whisper Large-v3, STT）**

* CUDA (RTX 4070): リアルタイム比 10x 以上、最高性能

* Vulkan (RTX 4070): CUDA 比 70〜90%、セットアップ容易

* ROCm (RX 7900 XTX): CUDA に近い性能

* Metal (M2): インタラクティブ遅延達成（短い音声なら 1 秒以下）

* CPU (Intel 近世代): 通常使用は可能だが即時感なし

*※ パフォーマンス値は公開ベンチマーク（whisper.cpp公式Discussion・snailtext.app等）より参照。環境により大きく異なる場合があります。*

**参考情報源**

* whisper.cpp 公式リポジトリ: https://github.com/ggml-org/whisper.cpp

* sherpa-onnx 公式: https://k2-fsa.github.io/sherpa/

* CrispASR: https://github.com/CrispStrobe/CrispASR

* AMD ROCm ドキュメント: https://rocm.docs.amd.com/

* Ollama 公式ドキュメント（ROCm/Vulkan サポート情報）

* snailtext.app ブログ: whisper.cpp の詳細技術解説