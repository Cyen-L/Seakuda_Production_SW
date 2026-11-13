# collect_station_health.ps1 - one row per station machine per minute.
# Run by the "SeakudaStationHealth" scheduled task; see install_station_health.ps1.
# The PostgreSQL password comes from pgpass.conf, never from this file.

$ErrorActionPreference = 'Stop'

$DbHost   = '192.168.100.2'
$DbName   = 'production_db'
$DbUser   = 'postgres'
$KeepDays = 1

# psql.exe ships with the PostgreSQL install; fall back to whatever version is
# present so a 17.x install does not silently break the task.
$Psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
if (-not (Test-Path $Psql)) {
    $Psql = (Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
             Sort-Object FullName -Descending |
             Select-Object -First 1).FullName
}
if (-not $Psql) { throw 'psql.exe not found under C:\Program Files\PostgreSQL' }

# "<station_id>:<ip>" - one line per MACHINE. FT and HP each run on more than
# one PC, so a station_id may legitimately appear more than once.
$Stations = @(
    'bs:192.168.100.101'
    'pc:192.168.100.102'
    'wd:192.168.100.103'
    'bc:192.168.100.104'
)

$ping = New-Object System.Net.NetworkInformation.Ping
$values = foreach ($entry in $Stations) {
    $station, $ip = $entry -split ':', 2

    # ICMP is the only thing the stations answer: every inbound TCP port and
    # NetBIOS 137 are dropped, so one ping is the whole liveness check.
    $reply = $null
    try { $reply = $ping.Send($ip, 1000) } catch { }
    if ($reply -and $reply.Status -eq 'Success') {
        "('$station', '$ip', true, $($reply.RoundtripTime), now())"
    } else {
        "('$station', '$ip', false, NULL, now())"
    }
}

$sql = @"
INSERT INTO public.ops_station_state (station_id, ip, ping_ok, rtt_ms, checked_at)
VALUES $($values -join ', ')
ON CONFLICT (station_id, ip) DO UPDATE
   SET ping_ok    = excluded.ping_ok,
       rtt_ms     = excluded.rtt_ms,
       checked_at = excluded.checked_at;

DELETE FROM public.ops_station_state
 WHERE checked_at < now() - interval '$KeepDays day';
"@

# -w: never prompt for a password, fail instead, so the task can never hang.
& $Psql -X -q -w -v ON_ERROR_STOP=1 -h $DbHost -U $DbUser -d $DbName -c $sql
if ($LASTEXITCODE -ne 0) { throw "psql failed with exit code $LASTEXITCODE" }
