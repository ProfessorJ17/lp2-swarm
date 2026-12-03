# LP2 swarm - one-line join (Windows PowerShell). ASCII-only on purpose:
# PS 5.1 mis-parses UTF-8 files without BOM.
# Usage:  irm https://raw.githubusercontent.com/ProfessorJ17/lp2-swarm/main/join.ps1 -OutFile $env:TEMP\lp2join.ps1
#         & $env:TEMP\lp2join.ps1 -Server <coordinator-url> [-Name solver-name] [-Email you@example.com]
param(
  [Parameter(Mandatory=$true)][string]$Server,
  [string]$Name = "",
  [string]$Email = ""
)
$ErrorActionPreference = "Stop"
if (-not $Name) { $Name = Read-Host "solver name (public leaderboard)" }
if (-not $Email) { $Email = Read-Host "email (optional, must be unique, blank to skip)" }
if (-not $Name) { $Name = "$env:COMPUTERNAME-$PID" }
$tmp = Join-Path $env:TEMP "lp2worker.py"
Write-Host "[*] LP2 swarm worker - coordinator: $Server  name: $Name"
Invoke-RestMethod "https://raw.githubusercontent.com/ProfessorJ17/lp2-swarm/main/worker.py" -OutFile $tmp
$py = "python"
if (-not (Get-Command python -ErrorAction SilentlyContinue)) { $py = "py" }
$argList = @("--server", $Server, "--name", $Name)
if ($Email) { $argList += @("--email", $Email) }
& $py $tmp @argList
