# collect_station_health.ps1 - one row per host address per minute.
# Run by the "SeakudaStationHealth" scheduled task; see install_station_health.ps1.
# The file name is kept because the task points at it; it probes hosts, not just stations.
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

# One line per address: the station PCs, then the servers and switches.
# Two FT machines are simply two lines; the address is the whole identity.
$Targets = @(
    '192.168.100.2'      # database server
    '192.168.100.101'    # BS
    '192.168.100.102'    # PC
    '192.168.100.103'    # WD
    '192.168.100.104'    # BC
    '192.168.100.251'    # core switch
    '192.168.100.252'    # access switch 1
    '192.168.100.253'    # access switch 2
    '192.168.100.254'    # access switch 3
)

$ping = New-Object System.Net.NetworkInformation.Ping
$values = foreach ($ip in $Targets) {
    # ICMP is the only thing the hosts answer: the stations drop every inbound
    # TCP port and NetBIOS 137, so one ping is the whole liveness check.
    $reply = $null
    try { $reply = $ping.Send($ip, 1000) } catch { }
    if ($reply -and $reply.Status -eq 'Success') {
        "('$ip', true, $($reply.RoundtripTime), now())"
    } else {
        "('$ip', false, NULL, now())"
    }
}

$sql = @"
INSERT INTO public.ops_host_state (ip, ping_ok, rtt_ms, checked_at)
VALUES $($values -join ', ')
ON CONFLICT (ip) DO UPDATE
   SET ping_ok    = excluded.ping_ok,
       rtt_ms     = excluded.rtt_ms,
       checked_at = excluded.checked_at;

DELETE FROM public.ops_host_state
 WHERE checked_at < now() - interval '$KeepDays day';
"@

# -w: never prompt for a password, fail instead, so the task can never hang.
& $Psql -X -q -w -v ON_ERROR_STOP=1 -h $DbHost -U $DbUser -d $DbName -c $sql
if ($LASTEXITCODE -ne 0) { throw "psql failed with exit code $LASTEXITCODE" }
