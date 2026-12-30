# What goes into Kuluchi.exe and the folder next to it. build.ps1 uses this.

import sys
from pathlib import Path

import numpy
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

PROJECT = Path(SPECPATH).parent
LIBRARIES = Path(numpy.__file__).parents[1]
sys.path.insert(0, str(PROJECT))

datas = [(str(PROJECT / "settings.toml"), "."), (str(PROJECT / "kuluchi" / "urdu_words.txt"), "kuluchi")]
# Microsoft's C++ runtime, in the version that the speech models need
binaries = [(str(file), ".") for file in (LIBRARIES.parents[1] / "Scripts").glob("*140*.dll")]
hidden = []
for package in ("transcribe_cpp", "transcribe_cpp_native", "supertonic", "onnx_asr", "kokoro_onnx", "espeakng_loader", "phonemizer", "livekit"):
    datas += collect_data_files(package)
    binaries += collect_dynamic_libs(package)
    # Their modules by name: PyInstaller would have to start them for that, which only works where the runtime is installed.
    for file in (LIBRARIES / package).rglob("*.py"):
        hidden.append(".".join(file.relative_to(LIBRARIES).with_suffix("").parts).removesuffix(".__init__"))
# Some libraries look up their own version, or each other's.
for line in (PROJECT / "requirements.txt").read_text(encoding="utf-8").splitlines():
    if "==" in line:
        datas += copy_metadata(line.partition("==")[0])

analysis = Analysis(
    [str(PROJECT / "installer" / "start.py")],
    pathex=[str(PROJECT)],
    datas=datas,
    binaries=binaries,
    hiddenimports=[*hidden, "win32timezone", "pycaw", "sounddevice"],
    excludes=["pytest", "_pytest", "pip", "setuptools", "matplotlib", "IPython", "pythonwin", "win32ui"],
)
# Claude Code is 0.3 GB, and not everybody uses Claude. Whoever does gets it from Anthropic's own package; see kuluchi/signin.py.
for part in (analysis.datas, analysis.binaries):
    part[:] = [entry for entry in part if "_bundled" not in Path(entry[0]).parts]

program = EXE(
    PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name="Kuluchi", console=False, upx=False,
    icon=str(PROJECT / "installer" / "build" / "kuluchi.ico"), version=str(PROJECT / "installer" / "build" / "version.txt"),
)
COLLECT(program, analysis.binaries, analysis.datas, name="Kuluchi", upx=False)
