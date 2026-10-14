================================================================================
 看板部署手册 (dashboards_setup) —— Grafana(运维) + Metabase(业务)
================================================================================
日期：2026-10-05
部署位置：跳板机（Windows，双网卡：有线 192.168.100.99 接测试内网 / WiFi 接办公网）
数据库：192.168.100.2:5432 / production_db

配套文件（见仓库根 README.md 的目录结构）：
  db/sql/dashboard_readonly_role.sql   看板只读角色（先跑这个）
  db/sql/ops_metrics.sql               趋势指标表
  db/ops/collect_ops_metrics.sh        趋势采集脚本（cron）
  db/dashboards/grafana_datasource.yaml   Grafana 数据源 provisioning
  db/dashboards/grafana_ops_dashboard.json Grafana 运维看板（可导入）
  db/dashboards/metabase_queries.sql      Metabase 业务查询示例
================================================================================


0. 先做三件事（在数据库服务器上，以 postgres）
--------------------------------------------------------------------------------
  # 1) 只读角色（口令自行设置；把文件里的 CHANGE_ME_strong_password 换掉）
  #    看板一律用 dash_ro，绝不用 seakuda（后者有写权限）
  sudo -u postgres psql -d production_db -f dashboard_readonly_role.sql

  # 2) 趋势指标表
  sudo -u postgres psql -d production_db -f ops_metrics.sql

  # 3) 采集脚本 + 定时（每 5 分钟）
  sudo cp collect_ops_metrics.sh /usr/local/bin/ && sudo chmod +x /usr/local/bin/collect_ops_metrics.sh
  sudo -u postgres /usr/local/bin/collect_ops_metrics.sh        # 先跑一次
  sudo crontab -e
  #   加：*/5 * * * * /usr/local/bin/collect_ops_metrics.sh >> /var/log/pg_metrics.log 2>&1

  验证：SELECT * FROM ops_metrics ORDER BY ts DESC LIMIT 3;


1. 离线下载清单（跳板机无外网，先在能上网的机器下载）
--------------------------------------------------------------------------------
  - Grafana for Windows (zip)：https://grafana.com/grafana/download?platform=windows
       例：grafana-11.x.x.windows-amd64.zip
  - Java 运行时 (JRE 11+)：Adoptium Temurin / Eclipse Temurin JRE for Windows x64
       例：OpenJDK17U-jre_x64_windows_hotspot_17.x.x.zip
  - Metabase：https://www.metabase.com/start/oss/   （下载 metabase.jar）
  下载后拷到跳板机，例如 C:\dashboards\


2. 安装 Grafana（Windows）
--------------------------------------------------------------------------------
  1) 解压 zip 到 C:\grafana
  2) 端口：默认 3000。新建/编辑 C:\grafana\conf\custom.ini：
        [server]
        http_port = 3000
  3) 放数据源 provisioning：
        把 grafana_datasource.yaml 放到
        C:\grafana\conf\provisioning\datasources\production_db.yaml
        （先把文件里的 dash_ro 口令填对）
  4) 启动：C:\grafana\bin\grafana-server.exe
        浏览器 http://localhost:3000 ，首次登录 admin / admin，然后改密。
  5) 导入看板：
        Dashboards → New → Import → 上传 grafana_ops_dashboard.json
        （数据源选 production_db；看板 uid = prod-db-ops）
  6) 开机自启（任选其一）：
        - 用 grafana 的 .msi 安装版（会自动注册 Windows 服务）；或
        - 用 NSSM 把 grafana-server.exe 注册成服务：
            nssm install Grafana "C:\grafana\bin\grafana-server.exe"
            nssm set Grafana AppDirectory "C:\grafana"
            nssm start Grafana

  自建的运维面板都查 production_db 数据源；趋势曲线（连接数/表增长）查 ops_metrics 表。


3. 安装 Metabase（Windows）
--------------------------------------------------------------------------------
  1) 装 JRE：解压 JRE zip，把 jre\bin 加入 PATH（或记下 java.exe 全路径）
  2) 建目录 C:\metabase，把 metabase.jar 放进去
  3) 端口避开 Grafana 的 3000（Metabase 默认也是 3000）：
        set MB_JETTY_PORT=3001
        建议写成启动脚本 start-metabase.bat：
            @echo off
            set MB_JETTY_PORT=3001
            cd /d C:\metabase
            "C:\dashboards\jre\bin\java.exe" -jar metabase.jar
  4) 首次启动后浏览器 http://localhost:3001 ，走 setup 向导，创建管理员账号。
  5) 连接数据库：Admin → Databases → Add database → PostgreSQL
        Host 192.168.100.2   Port 5432   Database production_db
        User dash_ro          Password <你设的口令>
        （勾选 "Use a secure connection (SSL)" 不选 / sslmode disable）
  6) 建模建议：
        - 把 employee / model / work_order / item 设为 Model（composition 表达"谁在谁里面"）；
        - 给 item.serial（结果表的 battery_id / product_serial 都指向它）加"显示名/说明"，设为可搜索；
        - 业务查询见 metabase_queries.sql，逐条存成 Saved Question，再摆到看板上。
  7) 开机自启：用 NSSM 把 start-metabase.bat 注册成服务（注意 Metabase 是 JVM，
        需要 1–2GB 内存）。
  8) Metabase 自身的应用库默认是 H2 文件（C:\metabase 下）——
        长期使用建议改指向 PostgreSQL 的一个独立库（避免 H2 损坏丢失看板定义）。

  访问：工程师 RDP 到跳板机用 localhost；管理者在办公网用跳板机的办公网 IP:3001。


4. 两个看板各放什么
--------------------------------------------------------------------------------
  运维（Grafana，grafana_ops_dashboard.json 已含）：
    - 连接数（当前 + 趋势）、缓存命中%、归档 archived/failed、
      表大小、慢查询 Top、长事务/活跃会话。
  业务（Metabase）：
    - 单颗电池追踪：{{battery_id}} → 上下文 / 各工站结果 / 焊点明细 / PC 图像信息
    - 单个产品追踪：{{product_serial}} → 整链一览 / FT 测试与步骤
    - 工站每日产量与通过率、工单进度、各工站当日产量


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
