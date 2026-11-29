# Start CodeSense locally on Windows: backend (FastAPI) + frontend (Vite).
#   .\start.ps1                          # ports 8000 / 5173
#   .\start.ps1 -ApiPort 8765 -WebPort 5180
param([int]$ApiPort = 8000, [int]$WebPort = 5173)

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Error "Backend venv missing. See README → Setup."; exit 1 }

Start-Process -FilePath $py -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port $ApiPort" -WorkingDirectory (Join-Path $root "backend")
$env:CODESENSE_API_URL = "http://127.0.0.1:$ApiPort"
Start-Process -FilePath "npx.cmd" -ArgumentList "vite --port $WebPort --strictPort" -WorkingDirectory (Join-Path $root "frontend")
Write-Host "CodeSense: http://localhost:$WebPort  (API http://127.0.0.1:$ApiPort/docs)"
