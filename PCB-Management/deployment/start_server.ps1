# ===========================================================================
# PCB Sensor Monitor - local server launcher for Windows (PowerShell 5.1+)
#
# Usage:
#   .\deployment\start_server.ps1                      # migrate + collectstatic + waitress on 0.0.0.0:8000
#   .\deployment\start_server.ps1 -Port 8000           # choose port
#   .\deployment\start_server.ps1 -BindHost 127.0.0.1  # only local access
#   .\deployment\start_server.ps1 -Dev                 # Django dev server (auto reload off)
#
# Configuration:
#   A copy of server.env.example saved as deployment\server.env is loaded
#   automatically (or point PCB_ENV_FILE to another file). Values in the env
#   file override inherited environment variables with the same name.
#   DJANGO_DEBUG defaults to false (production style); pass -Dev to force
#   Django's development server with DEBUG=true.
# ===========================================================================
[CmdletBinding()]
param(
    [string]$BindHost = "0.0.0.0",
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [switch]$Dev
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$BackendDir = Join-Path $ProjectDir "backend"
$Python = Join-Path $BackendDir ".venv\Scripts\python.exe"

$EnvFile = if ($env:PCB_ENV_FILE) { $env:PCB_ENV_FILE } else { Join-Path $ScriptDir "server.env" }

if (Test-Path -LiteralPath $EnvFile) {
    Write-Host "Loading environment from $EnvFile"
    foreach ($line in Get-Content -LiteralPath $EnvFile -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        $eq = $trimmed.IndexOf("=")
        if ($eq -lt 1) { continue }
        $name = $trimmed.Substring(0, $eq).Trim()
        $value = $trimmed.Substring($eq + 1).Trim()
        if ($value.Length -ge 2) {
            $first = $value[0]
            $last = $value[$value.Length - 1]
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        [Environment]::SetEnvironmentVariable($name, $value, "Process")
    }
}

if ($Dev) {
    $env:DJANGO_DEBUG = "true"
} elseif (-not $env:DJANGO_DEBUG) {
    $env:DJANGO_DEBUG = "false"
}

if (-not (Test-Path -LiteralPath $Python)) {
    Write-Error "Python virtualenv not found: $Python`nCreate it first: cd `"$BackendDir`"; python -m venv .venv; .venv\Scripts\python.exe -m pip install -r requirements.txt"
    exit 1
}

$ExitCode = 0
Push-Location $BackendDir
try {
    & $Python "manage.py" migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw "manage.py migrate failed with exit code $LASTEXITCODE" }

    if ($Dev) {
        Write-Host "Starting Django development server on http://${BindHost}:${Port}/"
        & $Python "manage.py" runserver "${BindHost}:${Port}" --noreload
        $ExitCode = $LASTEXITCODE
    }
    else {
        & $Python "manage.py" collectstatic --noinput --verbosity 0
        if ($LASTEXITCODE -ne 0) { throw "manage.py collectstatic failed with exit code $LASTEXITCODE" }

        Write-Host "Starting PCB Sensor Monitor on http://${BindHost}:${Port}/ (DJANGO_DEBUG=$($env:DJANGO_DEBUG))"
        & $Python "-m" "waitress" "--listen=${BindHost}:${Port}" "config.wsgi:application"
        $ExitCode = $LASTEXITCODE
    }
}
finally {
    Pop-Location
}

exit $ExitCode
