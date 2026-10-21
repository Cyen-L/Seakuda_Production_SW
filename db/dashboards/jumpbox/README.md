# Jump-box dashboards: Grafana + Metabase

Installs Grafana (ops) and Metabase (business) on the Windows jump box
(`192.168.100.99`). Both read `production_db` through the read-only role
`dash_ro`; Metabase keeps its own state in the `metabase_app` database on the
PostgreSQL server.

The `release/dashboards/` folder built alongside this document contains the
installers and the password-filled copies of these templates.

## 0. Copy the bundle

Copy the whole `dashboards` folder to the jump box as `C:\dashboards`.

Expected layout after step 0:

```
C:\dashboards\
  grafana-13.2.4.windows-amd64.msi
  temurin-jre-21-windows-x64.zip   (backup; jre\ is already extracted)
  jre\                             (Temurin 21, use jre\bin\java.exe)
  metabase-0.64.1.jar
  WinSW-x64.exe
  production_db.yaml
  dashboards.yaml
  grafana_ops_dashboard.json
  grafana_production_overview.json
  Metabase.xml
  start-metabase.bat
  metabase_queries.sql
```

## 1. Grafana

1. Run `grafana-13.2.4.windows-amd64.msi` (default install path:
   `C:\Program Files\GrafanaLabs\grafana`). The installer registers the
   `Grafana` Windows service.
2. Copy the datasource file:

   ```
   copy C:\dashboards\production_db.yaml ^
        "C:\Program Files\GrafanaLabs\grafana\conf\provisioning\datasources\production_db.yaml"
   ```

3. Copy the dashboard provider and the dashboard itself:

   ```
   copy C:\dashboards\dashboards.yaml ^
        "C:\Program Files\GrafanaLabs\grafana\conf\provisioning\dashboards\dashboards.yaml"
   copy C:\dashboards\grafana_ops_dashboard.json ^
        "C:\Program Files\GrafanaLabs\grafana\conf\provisioning\dashboards\grafana_ops_dashboard.json"
   copy C:\dashboards\grafana_production_overview.json ^
        "C:\Program Files\GrafanaLabs\grafana\conf\provisioning\dashboards\grafana_production_overview.json"
   ```

4. Restart the service and open Grafana:

   ```powershell
   Restart-Service Grafana
   Start-Process http://localhost:3000
   ```

   First login is `admin` / `admin`; change it immediately.
   The **Production** folder should contain two dashboards:
   `production_db - Ops` and `production_db - Production Overview`.
   If the datasource reports an error, check that
   `production_db.yaml` has the `dash_ro` password.

## 2. Metabase

1. The bundle already contains an extracted Temurin 21 JRE at
   `C:\dashboards\jre` (`jre\bin\java.exe`). If it needs rebuilding, extract
   `temurin-jre-21-windows-x64.zip` and keep the same `jre` folder name.
2. Create the app folder and put the jar there:

   ```
   mkdir C:\dashboards\metabase
   copy C:\dashboards\metabase-0.64.1.jar C:\dashboards\metabase\metabase.jar
   ```

3. Quick console test before installing the service:

   ```
   C:\dashboards\start-metabase.bat
   ```

   Open <http://localhost:3001> and complete the setup wizard. Stop the console
   with `Ctrl+C` once setup works. The `metabase_app` schema has already been
   migrated to v0.64.1, so the first start should be quick.

4. Install it as a service with WinSW:

   ```powershell
   copy C:\dashboards\WinSW-x64.exe C:\dashboards\Metabase.exe
   copy C:\dashboards\Metabase.xml C:\dashboards\Metabase.xml
   cd C:\dashboards
   .\Metabase.exe install
   .\Metabase.exe start
   ```

   `Metabase.exe` and `Metabase.xml` must share the same base name.
   `Metabase.xml` already carries `MB_SESSION_SECRET_KEY`; keep that value so
   existing sessions stay valid.

5. Add the production database in Metabase:

   ```
   Admin -> Databases -> Add database -> PostgreSQL
   Host      192.168.100.2
   Port      5432
   Database  production_db
   User      dash_ro
   Password  <the dash_ro password>
   SSL       off (sslmode=disable)
   ```

6. Build the business dashboard from `metabase_queries.sql`: paste each query
   as a Native query, save it as a Saved Question, then arrange them on a
   dashboard.

## 3. Windows firewall

Only the office network should reach the dashboards. Replace
`192.168.0.0/24` with the actual office subnet if it differs:

```powershell
New-NetFirewallRule -DisplayName "Grafana 3000" -Direction Inbound `
  -Protocol TCP -LocalPort 3000 -Action Allow -RemoteAddress 192.168.0.0/24
New-NetFirewallRule -DisplayName "Metabase 3001" -Direction Inbound `
  -Protocol TCP -LocalPort 3001 -Action Allow -RemoteAddress 192.168.0.0/24
```

Do **not** open 3000/3001 to `192.168.100.0/24` (production stations do not
need the dashboards).

## 4. Verify

```powershell
Get-Service Grafana, Metabase
Invoke-WebRequest http://localhost:3000/api/health -UseBasicParsing
Invoke-WebRequest http://localhost:3001/api/health -UseBasicParsing
```

From another machine on the office network:

```
http://192.168.100.99:3000
http://192.168.100.99:3001
```

## Notes

- Grafana state lives in `C:\Program Files\GrafanaLabs\grafana\data`
  (`grafana.db`) plus the provisioning files. Back these up when the jump box
  is reimaged.
- Metabase state lives in PostgreSQL (`metabase_app`), so it follows the
  database backup chain.
- If Grafana rejects `postgresVersion: 1800`, change it to `1600` in
  `production_db.yaml` and restart Grafana.
- Both services need the jump box to stay on. Windows Update restarts will
  interrupt the dashboards, not the production line.
