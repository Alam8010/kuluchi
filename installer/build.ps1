# Builds installer\build\Kuluchi-Setup.exe. It needs the environment that setup.ps1 makes, and two free tools:
#   PyInstaller   python -m pip install pyinstaller==6.22.3
#   Inno Setup 7  https://jrsoftware.org/isdl.php

param(
    [string]$Python = "$env:USERPROFILE\.kuluchi\venv\Scripts\python.exe",
    [string]$InnoSetup = "$env:LOCALAPPDATA\Programs\Inno Setup 7\ISCC.exe"
)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot

$version = & $Python "$here\prepare.py"
if ($LASTEXITCODE -ne 0) { throw "Making the icon and the licences didn't work." }
& $Python -m PyInstaller --noconfirm --log-level WARN --distpath "$here\build\dist" --workpath "$here\build\work" "$here\kuluchi.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller didn't work." }
& $InnoSetup /Qp "/DVersion=$version" "$here\kuluchi.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup didn't work." }
Get-FileHash "$here\build\Kuluchi-Setup.exe" | Format-List Hash, Path
