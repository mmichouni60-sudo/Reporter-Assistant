[CmdletBinding()]
param(
    [string]$Python = "",
    [Parameter(Mandatory=$true)]
    [string]$Destination
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Python) { $Python = Join-Path $Root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'Python venv not found. Set -Python to its full python.exe path.' }
$Python = (Resolve-Path -LiteralPath $Python).Path
Set-Location -LiteralPath $Root
& $Python -m app.deployment backup --destination $Destination
exit $LASTEXITCODE
