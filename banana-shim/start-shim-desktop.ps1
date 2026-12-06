# Banana Shim desktop launcher (ASCII only, no Chinese).
# Starts the guard process in background; service ready in ~20s on port 8790.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '..\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { $py = 'python' }
$guard = Join-Path $here 'guard-shim.py'
$alive = $false
try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('127.0.0.1', 8790); $c.Close(); $alive = $true } catch {}
if ($alive) { Write-Host '[OK] shim already running on 8790'; Start-Sleep -Seconds 2; exit 0 }
Start-Process -FilePath $py -ArgumentList ('"' + $guard + '"') -WorkingDirectory $here -WindowStyle Hidden
Write-Host '[..] shim starting, ready in about 20 seconds on http://127.0.0.1:8790/v1'
Start-Sleep -Seconds 3