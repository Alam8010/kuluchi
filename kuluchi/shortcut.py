"""Puts Kuluchi on the desktop and into the Start menu, with the chicken as his icon.

This is for the copy that runs from its folder; the installer does it by itself.
Run it again after you have moved the folder:  python -m kuluchi.shortcut
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .config import HOME, PROJECT

NAME = "My Kuluchi.lnk"  # another name than the installed version has, in case both are there
SIZES = (16, 24, 32, 48, 64, 128, 256)


def make(places: list[Path] | None = None) -> list[Path]:
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell, shellcon

    from .chicken import logo

    if places is None:
        places = [Path(shell.SHGetFolderPath(0, folder, None, 0)) for folder in (shellcon.CSIDL_DESKTOPDIRECTORY, shellcon.CSIDL_PROGRAMS)]
    icon = HOME / "kuluchi.ico"
    HOME.mkdir(parents=True, exist_ok=True)
    pictures = [logo(size) for size in SIZES]
    pictures[-1].save(icon, sizes=[(size, size) for size in SIZES], append_images=pictures[:-1])

    made = []
    for place in places:
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        link.SetPath(str(Path(sys.executable).with_name("pythonw.exe")))
        link.SetArguments("-m kuluchi")
        link.SetWorkingDirectory(str(PROJECT))
        link.SetIconLocation(str(icon), 0)
        link.SetDescription("Your voice assistant")
        # The same name that his window has, so that Windows shows both as one button in the taskbar
        about = link.QueryInterface(propsys.IID_IPropertyStore)
        about.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType("Kuluchi"))
        about.Commit()
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(os.fspath(place / NAME), 0)
        made.append(place / NAME)
    return made


if __name__ == "__main__":
    for path in make():
        print(f"Kuluchi is now here: {path}")
