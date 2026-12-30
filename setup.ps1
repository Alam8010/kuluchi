# Gets everything Kuluchi needs: Python, his libraries and the speech files (about 1.7 GB),
# and puts him on the desktop and into the Start menu.
# "Start Kuluchi.bat" runs this by itself when something is missing. Running it again does no harm.

$ErrorActionPreference = 'Stop'
$kuluchiHome = if ($env:KULUCHI_HOME) { $env:KULUCHI_HOME } else { "$env:USERPROFILE\.kuluchi" }
$python = "$kuluchiHome\venv\Scripts\python.exe"

function Assert-Worked([string]$what) {
    if ($LASTEXITCODE -ne 0) { throw "$what didn't work. The lines above say why." }
}

function Find-Python {
    $places = @("$env:LOCALAPPDATA\Programs\Python\Python313\python.exe", "$env:ProgramFiles\Python313\python.exe")
    $places | Where-Object { Test-Path $_ } | Select-Object -First 1
}

try {
    if (-not (Test-Path $python)) {
        $base = Find-Python
        if (-not $base) {
            Write-Host "Installing Python 3.13..."
            if (Get-Command winget -ErrorAction SilentlyContinue) {  # a brand-new Windows may not have it yet
                winget install --id Python.Python.3.13 --exact --scope user --silent --accept-source-agreements --accept-package-agreements
                $base = Find-Python
            }
            if (-not $base) {
                throw "Python didn't install by itself. On https://www.python.org/downloads/windows/ get the " +
                    "'Windows installer (64-bit)' of Python 3.13, run it, and then start Kuluchi again."
            }
        }
        Write-Host "Making a place for Kuluchi in $kuluchiHome ..."
        & $base -m venv "$kuluchiHome\venv"
        Assert-Worked "Making the Python environment"
    }

    Write-Host "Installing his libraries..."
    & $python -m pip install --quiet --disable-pip-version-check -r "$PSScriptRoot\requirements.txt"
    Assert-Worked "Installing the libraries"

    Set-Location $PSScriptRoot
    & $python -m kuluchi --check
    Assert-Worked "The last step"
    & $python -m kuluchi.shortcut
    Assert-Worked "Putting him on the desktop"
    Write-Host "Kuluchi is ready."
}
catch {
    Write-Host "`n$_" -ForegroundColor Red
    exit 1
}
