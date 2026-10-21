@echo off
rem Start Metabase in the foreground (for the first setup run).
rem Replace CHANGE_ME_strong_password with the metabase_app password.
set MB_DB_TYPE=postgres
set MB_DB_HOST=192.168.100.2
set MB_DB_PORT=5432
set MB_DB_DBNAME=metabase_app
set MB_DB_USER=metabase_app
set MB_DB_PASS=CHANGE_ME_strong_password
set MB_SESSION_SECRET_KEY=CHANGE_ME_session_secret
set MB_JETTY_HOST=0.0.0.0
set MB_JETTY_PORT=3001
"C:\dashboards\jre\bin\java.exe" -Xmx2g -jar "C:\dashboards\metabase\metabase.jar"
