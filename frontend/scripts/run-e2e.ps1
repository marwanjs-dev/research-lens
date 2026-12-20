$ErrorActionPreference = 'Stop'
$env:RESEARCHLENS_E2E_EXTERNAL_SERVER = '1'
$frontendRoot = Split-Path -Parent $PSScriptRoot
$server = Start-Process -FilePath node -ArgumentList './node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5174', '--strictPort' -WorkingDirectory $frontendRoot -WindowStyle Hidden -PassThru
try {
    Start-Sleep -Seconds 2
    Push-Location $frontendRoot
    try {
        npm run test:e2e
        exit $LASTEXITCODE
    } finally {
        Pop-Location
    }
} finally {
    Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
}
