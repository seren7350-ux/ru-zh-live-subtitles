# Third-party notices for the Windows packaging spike

This inventory records only information verified from the installed package
metadata, files shipped with the installed runtime, cached model metadata, or
the linked upstream source. It is not a substitute for a complete legal review.
The onedir build is unsigned and is intended for learning, research, and
non-commercial feasibility validation.

## Components included in the onedir application

| Component | Evaluated version | Verified license | Verification source |
|---|---:|---|---|
| Python | 3.11.9 | Python Software Foundation License Version 2 and the additional licenses listed by CPython | Installed `LICENSE.txt`; [Python license documentation](https://docs.python.org/3.11/license.html) |
| Tk/Tcl | 8.6 | Tcl/Tk license terms | Installed `tcl/tk8.6/license.terms`; [Tcl/Tk license page](https://www.tcl-lang.org/software/tcltk/license.html) |
| PyInstaller | 6.21.0 | GPL-2.0-or-later with the PyInstaller special exception | Installed distribution metadata and `COPYING.txt`; [PyInstaller license](https://pyinstaller.org/en/stable/license.html) |
| NumPy | 2.4.6 | BSD-3-Clause plus separately identified bundled-component licenses | Installed `License-Expression` and distribution `licenses/` directory |
| ONNX Runtime | 1.28.0 | MIT | Installed distribution metadata and `LICENSE` |
| onnx-asr | 0.12.0 | MIT | Installed distribution metadata and `LICENSE` |
| sounddevice | 0.5.5 | MIT | Installed distribution metadata; license header in `sounddevice.py` |
| PortAudio | wheel-bundled binary | MIT; the collected default Windows binary excludes the optional ASIO DLL | `_sounddevice_data/portaudio-binaries/README.md`; [PortAudio license](https://www.portaudio.com/license.html) |
| PyTorch | 2.10.0+cpu | BSD-3-Clause; bundled third-party components have their own notices | Official PyTorch CPU wheel metadata, `LICENSE`, and `NOTICE` |
| TorchAudio | 2.10.0+cpu | BSD-2-Clause; bundled third-party components have their own notices | Official PyTorch CPU wheel metadata and license files |
| Transformers | 5.14.1 | Apache-2.0 | Installed distribution metadata and `LICENSE` |
| Hugging Face Hub | 1.24.0 | Apache-2.0 | Installed distribution metadata and `LICENSE` |
| tokenizers | 0.22.2 | Apache-2.0 | Installed distribution classifier and license file |
| SentencePiece | 0.2.2 | Apache-2.0 | Installed `License-Expression` and license files |
| safetensors | 0.8.0 | Apache-2.0 | Installed distribution classifier and license file |
| CFFI | 2.1.0 | MIT-0 | Installed `License-Expression` and license file |
| Hydra Core | 1.3.2 | MIT | Installed distribution metadata and license file |
| OmegaConf | 2.3.0 | BSD-3-Clause | Installed distribution metadata and license file |
| SoundFile | 0.13.1 | BSD-3-Clause | Installed distribution metadata and license file |

The build preserves installed distribution metadata and relevant upstream
notices where PyInstaller hooks collect them. Python and Tk license files are
also explicitly copied into the onedir `licenses/` directory. A complete file
and binary review is still required before public distribution.

## External model assets that are not bundled

No model weights, Hugging Face snapshots, user cache, real WAV files, or tokens
are included in `dist`.

| External asset | Evaluated source | Verified license/boundary |
|---|---|---|
| Silero VAD 6.2.1 ONNX | Pinned official wheel asset prepared into the user's LocalAppData cache | MIT, verified from the cached wheel `LICENSE` and [upstream license](https://github.com/snakers4/silero-vad/blob/master/LICENSE) |
| GigaAM Multilingual Large CTC (current source default) | Official `ai-sage/GigaAM-Multilingual`, `large_ctc` at `3905cd51c3ed4e88c8edf33f3302969ba480a327` | MIT, stated by the [official model card](https://huggingface.co/ai-sage/GigaAM-Multilingual) and [upstream GigaAM license](https://github.com/salute-developers/GigaAM/blob/main/LICENSE) |
| GigaAM-v3 E2E RNN-T ONNX (explicit legacy and retained installer baseline) | `istupakov/gigaam-v3-onnx`, derived from the GigaAM project | MIT, stated by the [ONNX model card](https://huggingface.co/istupakov/gigaam-v3-onnx) and [upstream GigaAM license](https://github.com/salute-developers/GigaAM/blob/main/LICENSE) |
| NLLB-200 distilled 600M | `facebook/nllb-200-distilled-600M` | CC-BY-NC-4.0; non-commercial research model. See the [official model card](https://huggingface.co/facebook/nllb-200-distilled-600M). |

NLLB is a non-commercial candidate. Its weights remain outside the CPU onedir,
but the self-contained course-delivery installer includes them in the managed
model payload. No statement here approves commercial distribution. A full
export-control, privacy, and dependency audit remains required before any
distribution beyond this non-commercial feasibility evaluation.

## Shared onedir size work

The combined console/GUI onedir does not change third-party versions or license
boundaries. The validated conservative profile removes only installer
bookkeeping files such as wheel `RECORD`; package `METADATA`, entry points,
license files, notices, SBOM material, Python/Tk licenses, and every runtime DLL
remain included. See `docs/windows-package-size-optimization.md` for the exact
retained/excluded evidence. No claim of redistribution approval is made.

## CPU distribution candidate

The sole end-user distribution candidate uses the official PyTorch
`2.10.0+cpu` wheel together with the matching official TorchAudio CPU wheel
in a separate build environment and onedir. It does not mix CPU and CUDA Torch
runtimes, and its scan contains no CUDA runtime DLL. This changes neither the
PyTorch license boundary nor the separate model-license boundary above. The
existing CUDA spec remains an internal development and historical benchmark artifact;
it is not an end-user candidate and no GPU installer is produced.

The version 0.3.0 self-contained per-user CPU offline installer includes the
pinned Silero VAD 6.2.1 assets (MIT), official
`ai-sage/GigaAM-Multilingual` `large_ctc` at revision
`3905cd51c3ed4e88c8edf33f3302969ba480a327` (MIT), and
`facebook/nllb-200-distilled-600M` at revision
`f8d333a098d19b4fd9a8b18f94170487ad3f821d` (CC-BY-NC-4.0). Attribution and
license details are installed as `MODEL_LICENSES.txt`. NLLB remains restricted
to non-commercial use. No credential is included. The installer is unsigned,
locally validated only, not a public Release, and not an approved commercial
distribution.

The legacy `istupakov/gigaam-v3-onnx` backend remains an explicit developer
comparison path, but its weights are not part of the 0.3.0 required bundle.
The published 0.1.0 RNNT and 0.2.0 Large CTC installers and tags remain
unchanged; they are never overwritten or relabeled as the 0.3.0 candidate.

## Local classroom profile and evaluation

- The classroom recognizer uses the MIT-licensed GigaAM v3 E2E RNN-T weights in Istupakov's INT8 ONNX conversion. Its model directory includes the upstream license and model card. [Pinned ONNX snapshot](https://huggingface.co/istupakov/gigaam-v3-onnx/tree/322c3b29492673eb7d0b434bfa9dfb8653e34d02)
- CTranslate2 (MIT) runs the locally converted NLLB weights. Meta AI's CC-BY-NC-4.0 terms apply to the INT8 derivative. The converter writes attribution, the source revision and a description of the modification alongside the model. [CTranslate2 license](https://github.com/OpenNMT/CTranslate2/blob/270f605ba80d3c4dc5a73e6a40351420b3deab25/LICENSE) · [NLLB model card](https://huggingface.co/facebook/nllb-200-distilled-600M/tree/f8d333a098d19b4fd9a8b18f94170487ad3f821d)
- FLEURS evaluation excerpts and sentence references are from Google FLEURS under CC BY 4.0. The benchmark selects aligned Russian and Mandarin test prompts, converts the audio to PCM16 and generates recognition and translation hypotheses. The lecture evaluation uses the Savvateev and Zaliznyak items from Dan Grebenkin's Russian scientific lectures dataset, labeled Apache-2.0. The repository contains evaluation results and diagnostic examples. [FLEURS dataset card](https://huggingface.co/datasets/google/fleurs) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [Lecture dataset card](https://huggingface.co/datasets/dangrebenkin/long_audio_youtube_lectures)
