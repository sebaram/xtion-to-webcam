$ErrorActionPreference = 'Stop'
if (-not (Test-Path 'C:\Program Files\OpenNI2\Redist\OpenNI2.dll') -and
    -not (Test-Path 'C:\Program Files (x86)\OpenNI2\Redist\OpenNI2.dll')) {
    Write-Warning 'OpenNI2 not found. Install OpenNI2 2.2.0.33 x64: https://structure.io/openni'
}
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -U pip
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt
