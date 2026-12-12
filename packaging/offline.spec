# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from importlib.metadata import distribution
import sys
import tomllib
from PyInstaller.utils.hooks import get_module_file_attribute

root = Path(SPECPATH).parent
sys.path[:0] = [str(root / "src"), str(root / "packaging")]
from windows_resources import executable_version, write_icon

version = tomllib.loads((root / "pyproject.toml").read_text("utf8"))["project"]["version"]
app_icon = write_icon(Path(workpath) / "subtitles.ico")
portaudio = Path(get_module_file_attribute("sounddevice")).parent / "_sounddevice_data/portaudio-binaries"
notices = [(str(p), "licenses") for p in (root/"src/live_subtitles/vendor").glob("*LICENSE.txt")]
for name in ("numpy", "onnxruntime", "cffi", "pycparser", "sounddevice", "packaging",
             "typing_extensions", "PyYAML", "protobuf", "PyInstaller"):
    package = distribution(name)
    for item in package.files:
        if (".dist-info/licenses/" in str(item) or str(item).endswith(".dist-info/LICENSE")
                or str(item) in {"onnxruntime/LICENSE", "onnxruntime/ThirdPartyNotices.txt"}):
            notices.append((str(package.locate_file(item)), str(Path("licenses")/name/Path(item).parent)))
notices += [(str(Path(sys.base_prefix)/"LICENSE.txt"), "licenses/Python"),
            (str(Path(sys.base_prefix)/"tcl/tk8.6/license.terms"), "licenses/Tk"),
            (str(portaudio/"README.md"), "licenses/PortAudio"),
            (str(root/"packaging/notices/sentencepiece-LICENSE.txt"), "licenses"),
            (str(root/"THIRD_PARTY_NOTICES.md"), "licenses"),
            (str(root/"docs/model-assets-setup.md"), ".")]
a = Analysis([str(root/"packaging/entrypoint.py")], pathex=[str(root/"src")],
             binaries=[(str(portaudio/"libportaudio64bit.dll"), "_sounddevice_data/portaudio-binaries")],
             datas=notices, hiddenimports=["sounddevice", "onnxruntime", "sentencepiece", "tkinter"],
             excludes=["torch","torchaudio","onnx_asr","onnx","gigaam","transformers","huggingface_hub",
                       "ctranslate2","scipy","sympy","pytest","psutil","matplotlib","pandas","IPython","pyarrow",
                       "jupyter","sklearn","cv2","onnxruntime.transformers","onnxruntime.tools",
                       "onnxruntime.quantization","onnxruntime.training"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ru-zh-subtitles",
          icon=str(app_icon), version=executable_version(version),
          contents_directory="runtime", console=False, strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ru-zh-subtitles")
