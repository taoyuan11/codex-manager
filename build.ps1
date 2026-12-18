$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    uv sync --locked
    if ($LASTEXITCODE) { throw 'Dependency setup failed' }
    & .\.venv\Scripts\python.exe -m scripts.package
    if ($LASTEXITCODE) { throw 'Packaging or update verification failed' }
    Get-FileHash -LiteralPath 'dist\CodexManager-Windows-x64.zip','dist\CodexManager-source.zip' -Algorithm SHA256
} finally {
    Pop-Location
}
