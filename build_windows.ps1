param([string] $Python = '.\.venv314\Scripts\python.exe')

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    New-Item -ItemType Directory -Path 'build' -Force | Out-Null
    & $Python -m PyInstaller --name DatabaseBrowser --onefile --windowed --noupx --noconfirm `
        --paths src --distpath dist --workpath build --specpath build src/database_browser/__main__.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }
    Get-Item -LiteralPath 'dist/DatabaseBrowser.exe'
} finally {
    Pop-Location
}
