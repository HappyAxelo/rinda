# Start (or restart) the RINDA console on http://localhost:8740
# Ask RINDA is switched on when a free-plan key is saved in ~/.rinda/llm_api_key (use -NoAssistant to keep it off).
param([int]$Port = 8740, [switch]$Demo, [switch]$NoAssistant)
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$old = (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue).OwningProcess
if ($old) { Stop-Process -Id $old -Force; Start-Sleep 1 }
New-Item -ItemType Directory -Force (Join-Path $here "var") | Out-Null
if ($Demo) { $env:RINDA_DEMO = "1" } else { Remove-Item Env:RINDA_DEMO -ErrorAction SilentlyContinue }
$keyFile = Join-Path $env:USERPROFILE ".rinda\llm_api_key"
if (-not $NoAssistant -and ((Test-Path $keyFile) -or $env:RINDA_LLM_API_KEY)) { $env:RINDA_ASSISTANT = "on"; Write-Host "Ask RINDA: on (free-plan key found)" }
elseif (-not $env:RINDA_ASSISTANT) { Write-Host "Ask RINDA: off (no key in $keyFile)" }
Start-Process -FilePath python -WorkingDirectory $here `
  -ArgumentList "-m", "uvicorn", "--app-dir", "server", "main:app", "--host", "127.0.0.1", "--port", "$Port" `
  -RedirectStandardOutput (Join-Path $here "var\server.log") -RedirectStandardError (Join-Path $here "var\server.err") -WindowStyle Hidden
Write-Host "RINDA starting on http://localhost:$Port  (first start fits the models: about one minute)"
