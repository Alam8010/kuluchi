"""Makes what the installer needs besides the program: the logo as an icon, the version, and the licences of all parts."""

import shutil
import sys
from importlib.metadata import distributions
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kuluchi import __version__  # noqa: E402
from kuluchi.chicken import logo  # noqa: E402

BUILD = Path(__file__).with_name("build")
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
NOT_INCLUDED = {"pip", "pytest", "pluggy", "iniconfig", "setuptools", "ruff", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile"}

VERSION = """\
VSVersionInfo(
  ffi=FixedFileInfo(filevers=({n}), prodvers=({n}), mask=0x3F, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable("040904B0", [
      StringStruct("FileDescription", "Kuluchi"), StringStruct("ProductName", "Kuluchi"), StringStruct("CompanyName", "Kuluchi"),
      StringStruct("FileVersion", "{v}"), StringStruct("ProductVersion", "{v}"), StringStruct("OriginalFilename", "Kuluchi.exe"),
    ])]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])]),
  ],
)
"""


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    pictures = [logo(size) for size in SIZES]
    pictures[-1].save(BUILD / "kuluchi.ico", sizes=[(size, size) for size in SIZES], append_images=pictures[:-1])
    numbers = ", ".join([*__version__.split("."), "0"])
    (BUILD / "version.txt").write_text(VERSION.format(n=numbers, v=__version__), encoding="utf-8")

    licences = BUILD / "licences"
    shutil.rmtree(licences, ignore_errors=True)
    licences.mkdir()
    lines = []
    for part in sorted(distributions(), key=lambda part: part.name.lower()):
        if part.name.lower() in NOT_INCLUDED:
            continue
        about = part.metadata
        lines.append(f"{part.name} {part.version}: {about.get('License-Expression') or (about.get('License') or 'see its licence file').splitlines()[0]}")
        for file in part.files or []:
            if any(word in file.name.upper() for word in ("LICENSE", "LICENCE", "COPYING", "NOTICE")) and file.suffix not in (".py", ".pyc"):
                source = Path(part.locate_file(file))
                if source.is_file():
                    shutil.copyfile(source, licences / f"{part.name} - {file.name}{'' if file.suffix == '.txt' else '.txt'}")
    (licences / "0 - all parts.txt").write_text(ABOUT.format(parts="\n".join(lines)), encoding="utf-8")
    print(__version__)


ABOUT = """\
Kuluchi {{v}} is free software. Its source code is at https://github.com/Alam8010/kuluchi
It is put together from the parts below. Their licences are in this folder. Two of them, phonemizer and eSpeak NG,
are under the GNU General Public License, version 3 or later, so this program as a whole may be used, shared and
changed under that licence too. It comes without any warranty.

Models that he downloads:
NVIDIA Parakeet TDT 0.6B v2 (hearing English): CC BY 4.0, by NVIDIA, converted by istupakov
GigaAM Urdu (hearing Urdu): MIT, by umairmukati, built on GigaAM Multilingual by ai-sage
Supertonic 3 (speaking): OpenRAIL-M, by Supertone. It must not be used to deceive people or to imitate them without their consent.
Kokoro 82M (British voices): Apache 2.0, by hexgrad
Smart Turn v3.2: BSD 2-Clause, by Daily. Silero VAD: MIT, by the Silero team
Gemma 4 and Qwen 3.5 (offline models): Apache 2.0, by Google and by Alibaba. llama.cpp, which runs them: MIT
The list of Urdu words: CC BY-SA 4.0; see the README of the project

Libraries:
{parts}
""".replace("{{v}}", __version__)


if __name__ == "__main__":
    main()
