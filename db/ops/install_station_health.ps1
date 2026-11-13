# install_station_health.ps1 - register the 1-minute station probe on the jump box.
# Run in an ELEVATED PowerShell:
#   powershell -ExecutionPolicy Bypass -File install_station_health.ps1
#
# Needs: PostgreSQL client (psql.exe) and public.ops_station_state in production_db.

$ErrorActionPreference = 'Stop'

$TaskName = 'SeakudaStationHealth'
$DbHost   = '192.168.100.2'
$DbName   = 'production_db'
$DbUser   = 'postgres'

$Psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
if (-not (Test-Path $Psql)) {
    $Psql = (Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
             Sort-Object FullName -Descending |
             Select-Object -First 1).FullName
}
if (-not $Psql) { throw 'psql.exe not found: install PostgreSQL with Command Line Tools first' }
Write-Host "psql: $Psql"

# The task runs as SYSTEM, so libpq looks for pgpass.conf in the system profile.
$pgpassDir  = Join-Path $env:SystemRoot 'System32\config\systemprofile\AppData\Roaming\postgresql'
$pgpassFile = Join-Path $pgpassDir 'pgpass.conf'
Write-Host "pgpass: $pgpassFile"
if (-not (Test-Path $pgpassFile)) {
    New-Item -ItemType Directory -Force -Path $pgpassDir | Out-Null
    $secure = Read-Host "Password for $DbUser@$DbHost" -AsSecureString
    $plain  = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
                  [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    '{0}:5432:{1}:{2}:{3}' -f $DbHost, $DbName, $DbUser, $plain |
        Set-Content -Path $pgpassFile -Encoding ascii
    icacls $pgpassFile /inheritance:r /grant:r 'SYSTEM:(F)' 'Administrators:(F)' | Out-Null
    Write-Host 'pgpass written (SYSTEM + Administrators only)'
}

$table = & $Psql -X -A -t -w -h $DbHost -U $DbUser -d $DbName `
                 -c "SELECT to_regclass('public.ops_station_state')"
if ($table -notmatch 'ops_station_state') {
    throw 'table missing: run db/sql/ops_dashboard_tables.sql on the database server first'
}

$target = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'collect_station_health.ps1'
if (-not (Test-Path $target)) { throw "collector not found next to this script: $target" }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
          -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$target`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
           -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force | Out-Null
Write-Host "task registered: $TaskName"

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 3

& $Psql -X -w -h $DbHost -U $DbUser -d $DbName -c `
    "SELECT station_id, host(ip) AS ip, ping_ok, rtt_ms, checked_at FROM public.ops_station_state ORDER BY station_id, ip"
