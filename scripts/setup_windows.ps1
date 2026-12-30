# Execute na raiz do projeto. Nao altera politicas de seguranca do Windows.
$ErrorActionPreference = 'Stop'
function Invoke-Checked {
    param([string]$Exe, [string[]]$ArgumentList)
    & $Exe @ArgumentList
    if ($LASTEXITCODE -ne 0) { throw "Falha em $Exe (codigo $LASTEXITCODE). Pare e envie o erro acima, sem credenciais." }
}
Push-Location (Join-Path $PSScriptRoot '..')
$previous = [Environment]::GetEnvironmentVariable('DISABLE_SQLALCHEMY_CEXT', 'Process')
try {
    if (!(Test-Path '.\.venv\Scripts\python.exe')) {
        if (!(Get-Command py -ErrorAction SilentlyContinue)) { throw 'Instale Python 3.12 de python.org e o Python Launcher.' }
        Invoke-Checked 'py' @('-3.12', '-m', 'venv', '.venv')
    }
    $python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
    Invoke-Checked $python @('-c', 'import sys; assert sys.version_info[:2] in ((3,12),(3,13)), "Use Python 3.12 ou 3.13"; print(sys.version)')
    # Build sem extensoes opcionais de SQLAlchemy; nao reutiliza wheel compilado em cache.
    $env:DISABLE_SQLALCHEMY_CEXT = '1'
    Invoke-Checked $python @('-m','pip','install','--index-url','https://pypi.org/simple','--no-cache-dir','--no-binary=sqlalchemy','-r','requirements-dev.txt')
    # Garante a variante pura inclusive se ja havia uma instalacao com a mesma versao.
    Invoke-Checked $python @('-m','pip','install','--index-url','https://pypi.org/simple','--no-cache-dir','--force-reinstall','--no-deps','--no-binary=sqlalchemy','--constraint','requirements.txt','sqlalchemy')
    Invoke-Checked $python @('-m','pip','check')
    Invoke-Checked $python @('-m','scripts.check_environment','--require-pure-sqlalchemy')
    if (!(Test-Path '.env')) { Copy-Item '.env.example' '.env'; Write-Host '.env criado. Preencha a chave somente no arquivo local.' }
    Write-Host 'Instalacao e verificacao de imports concluidas. Execute o teste Gemini e pytest.' -ForegroundColor Green
} finally {
    [Environment]::SetEnvironmentVariable('DISABLE_SQLALCHEMY_CEXT', $previous, 'Process')
    Pop-Location
}
