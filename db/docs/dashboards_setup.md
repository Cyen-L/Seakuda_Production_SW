================================================================================
 看板部署手册 (dashboards_setup) —— Grafana(运维) + Metabase(业务)
================================================================================
日期：2026-10-05（2026-10-19 更新）
部署位置：跳板机（Windows，双网卡：有线 192.168.100.99 接测试内网 / WiFi 接办公网）
数据库：192.168.100.2:5432 / production_db

现状（2026-10-19）：
  ✅ 数据库侧已就绪：dash_ro 已换口令并授予 pg_read_all_stats（能看全量 SQL 文本）；
     ops_metrics 表已建，collect_ops_metrics.sh 每 5 分钟采集；
     metabase_app 库/角色已建（Metabase 应用库走 PostgreSQL，不用 H2）。
  ⬜ 跳板机侧：离线包已生成在 db/dashboards/jumpbox/packages/，
     按 db/dashboards/jumpbox/README.md 安装 Grafana + Metabase。

配套文件（见仓库根 README.md 的目录结构）：
  db/sql/dashboard_readonly_role.sql   看板只读角色（幂等，口令用 -v 传入）
  db/sql/ops_metrics.sql               趋势指标表
  db/sql/metabase_app_db.sql           Metabase 应用库 metabase_app
  db/ops/collect_ops_metrics.sh        趋势采集脚本（cron 每 5 分钟）
  db/ops/install_ops_metrics.sh        装采集脚本 + cron（幂等）
  db/dashboards/grafana_datasource.yaml   Grafana 数据源 provisioning 模板
  db/dashboards/grafana_ops_dashboard.json Grafana 运维看板（可导入）
  db/dashboards/metabase_queries.sql      Metabase 业务查询示例
  db/dashboards/jumpbox/                  跳板机安装包模板与说明
================================================================================


0. 先做四件事（在数据库服务器上，以 postgres）
--------------------------------------------------------------------------------
  # 1) 只读角色（幂等；口令不要写进仓库）
  psql -h 192.168.100.2 -U postgres -d production_db \
       -v dash_password='<dash_ro 口令>' \
       -f db/sql/dashboard_readonly_role.sql

  # 2) 趋势指标表
  psql -h 192.168.100.2 -U postgres -d production_db \
       -f db/sql/ops_metrics.sql

  # 3) Metabase 自己的应用库（独立角色；不用默认 H2）
  psql -h 192.168.100.2 -U postgres -d postgres \
       -v app_password='<metabase_app 口令>' \
       -f db/sql/metabase_app_db.sql

  # 4) 采集脚本 + 定时（每 5 分钟）
  sudo bash db/ops/install_ops_metrics.sh

  验证：SELECT * FROM ops_metrics ORDER BY ts DESC LIMIT 3;
        psql -U dash_ro -d production_db -c "SELECT count(*) FROM ops_metrics;"


1. 离线包（已经生成，不用再下载）
--------------------------------------------------------------------------------
  db/dashboards/jumpbox/packages/ 里已包含：
    grafana-13.2.4.windows-amd64.msi
    temurin-jre-21-windows-x64.zip
    metabase-0.64.1.jar
    WinSW-x64.exe
    production_db.yaml          （已填好 dash_ro 口令）
    dashboards.yaml
    grafana_ops_dashboard.json
    grafana_production_overview.json
    Metabase.xml                （已填好 metabase_app 口令）
    start-metabase.bat
    metabase_queries.sql
    README.md                   （详细步骤）

  把这个目录整个拷到跳板机，例如 C:\dashboards\。
  详细的逐条安装步骤见 db/dashboards/jumpbox/README.md，下面只列要点。
  主机在线探针（probe\ 里的两个 .ps1）也在那份 README 的 §5。


2. 安装 Grafana（Windows）
--------------------------------------------------------------------------------
  1) 运行 grafana-13.2.4.windows-amd64.msi（默认装到
     C:\Program Files\GrafanaLabs\grafana，自动注册 Grafana 服务）
  2) 拷数据源：
     C:\dashboards\production_db.yaml
       → ...\conf\provisioning\datasources\production_db.yaml
  3) 拷看板 provisioning：
     C:\dashboards\dashboards.yaml
     C:\dashboards\grafana_ops_dashboard.json
     C:\dashboards\grafana_production_overview.json
       → ...\conf\provisioning\dashboards\
  4) Restart-Service Grafana
     浏览器 http://localhost:3000，首次登录 admin / admin，立即改密。
     看板会出现在 Production 文件夹下：
       - production_db - Ops（uid=prod-db-ops）
       - production_db - Production Overview（uid=prod-db-overview）
  5) 若数据源报错，先检查 production_db.yaml 里的 dash_ro 口令；
     若 Grafana 不认 postgresVersion: 1800，改成 1600 再重启。
  6) 备份告警（2026-11-13 加）：把 C:\dashboards\alerting\backup_alerts.yaml 拷到
     ...\conf\provisioning\alerting\，把 addresses 改成收件邮箱、在 grafana.ini 里配好
     [smtp]（enabled / host / from_address），再 Restart-Service Grafana。
     规则每小时查一次 ops_backup_health.base_age_d，> 8 且持续 2 小时才发信，
     与 check_backup_health.sh 的 MAX_BASE_AGE_D 同阈值。
     注意：Grafana 11 起看板 JSON 里的 legacy alert 已不支持，只能走 provisioning 文件。

  自建的运维面板都查 production_db 数据源；趋势曲线（连接数/表增长）查 ops_metrics 表。


3. 安装 Metabase（Windows）
--------------------------------------------------------------------------------
  1) JRE 已解压在 C:\dashboards\jre（保证有 jre\bin\java.exe；zip 留作备份）
  2) 建 C:\dashboards\metabase，把 metabase-0.64.1.jar 改名为 metabase.jar 放进去
  3) 先用 C:\dashboards\start-metabase.bat 前台跑一次，浏览器
     http://localhost:3001 走 setup 向导，创建管理员账号；Ctrl+C 停掉
  4) 装成服务（WinSW）：
        copy C:\dashboards\WinSW-x64.exe C:\dashboards\Metabase.exe
        copy C:\dashboards\Metabase.xml C:\dashboards\Metabase.xml
        cd C:\dashboards
        .\Metabase.exe install
        .\Metabase.exe start
     （Metabase.exe 与 Metabase.xml 必须同名）
  5) 连接业务库：Admin → Databases → Add database → PostgreSQL
        Host 192.168.100.2   Port 5432   Database production_db
        User dash_ro          Password <dash_ro 口令>
        SSL 不勾 / sslmode disable
  6) 建模建议：
        - 把 employee / model / work_order / item 设为 Model（composition 表达"谁在谁里面"）；
        - 给 item.serial（结果表的 battery_id / product_serial 都指向它）加"显示名/说明"，设为可搜索；
        - 业务查询见 metabase_queries.sql，逐条存成 Saved Question，再摆到看板上。
  7) Metabase 自己的应用库已经是 PostgreSQL 的 metabase_app
     （Metabase.xml / start-metabase.bat 里的 MB_DB_* 已配好），
     不再使用 H2；发布前已在发布机上执行过 `migrate up`（1466 个 change set），
     看板定义跟着数据库备份走（每日 dump 已包含 metabase_app）。
  8) 访问：工程师 RDP 到跳板机用 localhost；管理者在办公网用跳板机办公网 IP:3001。

  防火墙：3000/3001 只对办公网网段放行（例 192.168.0.0/24），
  不要对 192.168.100.0/24 开放。


4. 看板分工（2026-10-19 确定：B 方案）
--------------------------------------------------------------------------------
  Grafana（固定口径、挂墙 / 运维）：
    - production_db - Ops（grafana_ops_dashboard.json）
      备份恢复（最新 dump / base backup / 待归档 WAL / 最近演练 / 磁盘）、
      各工站写入与查询频率、DB 健康（连接 / 缓存 / 长事务 / 慢查询 / 表大小 / 行增长）。
      注意：查询频率来自 pg_stat_statements 按工站角色的 calls，是代理指标。
    - production_db - Production Overview（grafana_production_overview.json，
      uid=prod-db-overview）
      今日成品/BS/PC/WD/FT/HP 完成数、今日不良、待 HiPot、近 14 天成品与
      工站产出、工单产出、最近成品/不良。**固定口径，不做筛选**。
  Metabase（业务自助、钻取 / 追溯）：
    - 单件追溯：电池/成品整链、WD 焊点、FT 步骤、HP 明细、PC 图像元数据
    - 工单与型号：工单产出、各工站日产量与通过率
    - 工站质量：FT 失败步骤 Top、WD 焊点 NG、FT/HP 每日通过率
    - 查询与看板映射见 metabase_queries.sql 顶部（1-13）

  说明：work_order 目前只有 id / product_model_id / status，**没有目标数量**，
  所以工单进度只能显示"已产出数 + 状态"，算不了完成率；要百分比得先加数量列。


5. 网络与端口
--------------------------------------------------------------------------------
  - 跳板机有线口 192.168.100.99 连测试内网 → 访问 192.168.100.2:5432。
  - 跳板机 WiFi 连办公网 → 管理者从办公网访问 Metabase(3001)/Grafana(3000)。
  - Windows 防火墙放行入站 TCP 3000、3001（仅"专用/域"配置文件，别对公网）。
  - 别把这两个端口暴露到公网；它们是运维入口机器上的服务。


6. 负载与安全注意
--------------------------------------------------------------------------------
  - 看板一律用 dash_ro：已设 default_transaction_read_only=on + statement_timeout=30s，
    防止误写和跑飞的大查询。
  - Grafana/Metabase 的刷新间隔别太密（Grafana 已设 1m）；业务大表查询尽量带时间范围。
  - 直连生产库会有开销；如果以后压力大，可考虑只读副本或把 Metabase 数据落到只读快照。
  - 跳板机本是运维入口，多跑两个 Web 服务会扩大暴露面：限内网/办公网访问。


7. 故障排查
--------------------------------------------------------------------------------
  Q: Grafana 面板报 "permission denied for table xxx"
  A: dash_ro 没权限。以 owner 重新执行 dashboard_readonly_role.sql（含 DEFAULT PRIVILEGES）。
  Q: 趋势面板是空的
  A: 采集脚本没跑。检查 crontab 与 /var/log/pg_metrics.log，确认 ops_metrics 有行。
  Q: Metabase 起不来 / 端口占用
  A: 3000 被 Grafana 占了 → 确认 MB_JETTY_PORT=3001；java 未装 → 检查 JRE。
  Q: 从办公网打不开看板
  A: Windows 防火墙没放行 3000/3001；或绑定了错误网卡。
  Q: 图像看不到
  A: image_bytes 是 BYTEA，Metabase 不能内联显示图片；需要单独的图像接口/页面。
================================================================================
