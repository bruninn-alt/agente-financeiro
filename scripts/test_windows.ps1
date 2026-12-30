$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    $python = '.\.venv\Scripts\python.exe'
    if (!(Test-Path $python)) { throw 'Execute primeiro .\scripts\setup_windows.ps1' }
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Testes falharam (codigo $LASTEXITCODE)." }
} finally { Pop-Location }
