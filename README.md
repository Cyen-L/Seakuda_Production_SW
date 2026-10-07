================================================================================
 Seakuda 产线数据中台 —— 总纲 / 索引 (README)
================================================================================
最后更新：2026-10-06
本仓库是「电池组装产线自动化测试数据中台」的 monorepo：
  apps/  四个工站桌面应用（各自独立打包发布）
  db/    数据库工程资料（文档 / 建表与迁移脚本 / 运维 / 看板）
本文件是总纲与索引；细节见 db/docs/ 下各文档。

一句话现状：
  生产库 production_db（PostgreSQL 18）结构已完成评审与优化，并已拆出 battery_model；
  四个应用已改造以匹配新库结构（produced_time / pc_image）。
  剩下的主要是「运维收尾（备份/NTP）」与「看板落地」。

================================================================================
1. 目录结构
================================================================================
Seakuda_Production_SW/            （monorepo，根目录为 git 仓库）
├─ README.md            本文件（总纲 + 索引 + 关键信息）
├─ requirements.txt     应用运行依赖（从源码运行时用；打包 .exe 会内嵌）
├─ .gitattributes       换行规范（文本 LF / Windows 脚本 CRLF）
├─ build.bat            一键构建五个工站应用（或单个：build.bat main|bs|pc|wd|bc）
├─ shared/              跨应用共享代码（目前：activity_log CSV 日志写入器）
├─ apps/                五个工站应用（各含自己的 env/，统一由根 build.bat 打包）
│   ├─ SkSB_Main/       全库通用 CRUD 管理界面（含 "Create" 向导）
│   ├─ SkSB_BS/         电池分选（Applent AT526B；旧的远端仓库名为 AT526B）
│   ├─ SkSB_PC/         极性检查（YOLO 视觉）
│   ├─ SkSB_WD/         焊接数据（解析焊机 Excel 并上传）
│   └─ SkSB_BC/         BC 装配（扫条码把零部件映射起来并分配序列号）
├─ release/             打包产物（由根 build.bat 生成；已 gitignore）
├─ db/                  数据库工程资料
│   ├─ docs/            文档（背景/手册/方案）
│   ├─ sql/             建表与迁移脚本（对库执行的）
│   ├─ ops/             运维脚本（备份/WAL/监控/采集）
│   └─ dashboards/      Grafana / Metabase 配置
└─ backups/             备份文件（含迁移前整库 dump；已 gitignore）

  说明：四个应用由早期四个独立仓库于 2026-10-06 用 git subtree 合并进本 monorepo，
        历史完整保留。旧的四个 GitHub 仓库（github.com/Cyen-L/*）仍在。

================================================================================
2. 文件清单与状态
================================================================================
【apps/】（五个工站应用；每个含 config.ini.example，本地 config.ini 不入库）
  SkSB_Main/    通用 CRUD 管理（schema 无关，启动时 introspect 库结构）+ 建记录向导
  SkSB_BS/      电池分选：连 AT526B，逐电芯测电压/电阻；离线队列 offline_store.py
  SkSB_PC/      极性检查：YOLO 视觉判极性；离线队列 offline.py；图像存 pc_image
  SkSB_WD/      焊接：扫焊机 Excel，按 products/*.json 布局匹配焊点后上传
  SkSB_BC/      BC 装配：扫成品序列 + 电池 + 逐件扫零部件，按 BOM 校验、一条事务落库
                序列号规则在 config.ini 的 [serial] 段：零件/电池实例 16 位、
                成品实例 23 位，前 6 位须是库中已有 part / battery_model / product
                带电池的成品（product.battery_model_id 非空）必须扫电池：该行由 BS
                登记在 product_unit.battery_id，BC 只把印刷序列号挂上去（bc_assembly）；
                无电池的成品由 BC 新建 product_unit 行

【db/docs/】
  PROJECT_NOTES.txt        项目交接笔记：背景、决策、变更史、踩过的坑、命令速查
  ENGINEER_GUIDE.txt       工程师手册：从零部署、备份、恢复(PITR)、监控、FAQ
  ops_setup.md             运维基建：备份三层 / WAL 归档 / chrony 对时 / 参数
  dashboards_setup.md      看板部署：Windows 装 Grafana + Metabase、连库、导入
  battery_model_proposal.md 电池型号拆分的设计依据（**已实施**）

【db/sql/】  （✅=已在 production_db 执行；⬜=未执行）
  PostgreSQL.txt           权威建表 DDL（15 表）+ Installation + V3.0 方案
  schema.sql               纯 DDL，从零部署直接 psql 导入（由 PostgreSQL.txt 抽取）
  production_db_migration.sql  存量迁移：check_time→produced_time、product CHECK、
                               part_unit UNIQUE                                ✅
  optimize_schema.sql      优化：produced_time 索引、NOT NULL、INTEGER→BIGINT、
                               wd_detail 约束                                  ✅
  pc_image_migration.sql   PC 图像拆到 pc_image（含 Phase2 删列，均已执行）      ✅
  fk_result_product_unit.sql   结果表 battery_id → product_unit 外键            ✅
  battery_model_migration.sql  拆出 battery_model（型号/阈值）                  ✅
  create_fc_tables.sql     建 fc_result / fc_detail                             ✅
  grant_app_privileges.sql 给应用角色 seakuda 授权                              ✅
  comment_key_columns.sql  关键列的库内注释（product_unit 两种身份等）           ✅
  timestamp_timezone_fix.sql   修正存量时间戳（差一个工站时区，见 §6）           ✅
  dashboard_readonly_role.sql  建看板只读角色 dash_ro                            ⬜
  preflight_checks.sql     迁移前数据预检（只读）                                ✅
  ops_metrics.sql          趋势指标表（供 Grafana 画曲线）                        ⬜

【db/ops/】
  deploy_ops.sh            一键部署 备份/WAL归档/监控（自包含）      ✅已运行（见 §7 待补）
  backup_production_db.sh  每日 pg_dump 备份脚本（deploy 会内嵌一份）
  collect_ops_metrics.sh   趋势采集脚本（cron 每 5 分钟）             ⬜未执行

【db/dashboards/】
  grafana_datasource.yaml  Grafana 数据源 provisioning（uid=prod-db）  ⬜待部署
  grafana_ops_dashboard.json  Grafana 运维看板（可导入）               ⬜待导入
  metabase_queries.sql     Metabase 业务查询（单电池/单产品追踪等）      ⬜待导入

【backups/】
  backup_pre_battery_model.dump  电池型号拆分**前**的整库备份（本机，≈880KB）

================================================================================
3. 环境与访问
================================================================================
服务器：seakuda-production-server
    OS  Ubuntu 26.04 LTS
    DB  PostgreSQL 18.6
    内存 8GB（采购单写 64GB，实际 8GB）
    IP  192.168.100.2:5432（内网 192.168.100.0/24，无网关）
    还跑着 Redis（127.0.0.1）与 API（8080，方案规划）

本机（agent 所在 Windows）
    有网卡 192.168.100.125（在测试内网内，可直连）
    psql/pg_dump：C:\Program Files\pgAdmin 4\runtime\psql.exe（pg_dump.exe 同目录）

【权限模型 —— 重要】
    库 owner = seakuda；**表/序列 owner = postgres**。
    seakuda：原始无权限，2026-10-05 已 GRANT（CRUD + 序列）；**只能 DML**。
    DDL/迁移/建表/授权 → 必须 **postgres**（表 owner）。
    postgres 平时用服务器本机 `sudo -u postgres psql`（peer 免密）。
    （2026-10-05 用户临时给 postgres 设了口令供远程执行迁移；**建议事后轮换**。）

连接示例
    # 应用角色（远程）
    psql -h 192.168.100.2 -U seakuda -d production_db
    # 超管（服务器本机）
    sudo -u postgres psql -d production_db
    # 执行脚本（postgres 读不了家目录 → 用 < 重定向或放 /tmp）
    sudo -u postgres psql -d production_db < xxx.sql

================================================================================
4. 当前库结构（18 张表）
================================================================================
主数据
  employee        id, name, bs_access, pc_access, wd_access, bc_access, fc_access, active
  battery_model   id, name, cell_count, 电压/电阻上下限, holding_duration,
                  voltage/resistance_range_threshold   —— 电池"型号/规格"
                  170000=BUB40-30(4 芯)、170004=BAT360-8(28 芯)
  product         id, name(可空), battery_model_id(可空)  —— 成品/半成品"定义"
                  示例：905051 BUB(bm 170000)、905021 48V Battery(bm 170004)、
                        901050 UPS、901155 2 Bay Charger、902011 Smart Cradle、
                        902012 Standard Cradle、902051 LCD
                  battery_model_id = 该产品**所用电池型号**（唯一链接；电池不进 BOM）
  part            id, name                              —— 零件**型号**目录（型号id + 名称）
  product_part    product_id, part_id, quantity(复合PK) —— **BOM**：哪个成品含哪些零件型号、各几个
  product_subassembly parent_product_id, child_product_id, quantity —— BOM：某产品含某**子产品**、几个
  work_order      id, product_id, status
                  260004→905021、WO_BAT04→905051、WO_BAT28→905021

单元/装配/零件
  product_unit    id, wo_id, battery_id(UNIQUE,可空)  —— **成品实例**（含 0/1 电池）
  bc_assembly     product_serial(PK), product_unit_id(UNIQUE), employee_id, created_at
                  —— 成品→序列号，与 product_unit **1:1**
  part_unit       id, product_unit_id(FK→product_unit), part_id
                  —— 零件**实例**（扫到的条码），锚 product_unit.id
  unit_subassembly parent_unit_id, child_unit_id(UNIQUE) —— 某装配实际装入的**子 unit**（多级装配层级链）

结果（按 battery_id；一测定终身 = battery_id UNIQUE）
  bs_result       id, employee_id, battery_id(UNIQUE), produced_time,
                  voltage[], voltage_max/min/mean/range, resistance[], resistance_max/min/mean/range
                  —— **BS = Battery Sorting，无 pass/fail；能进表即通过**
  pc_result       id, employee_id, battery_id(UNIQUE), produced_time, force_pass
                  —— PC 无 Fail；force_pass = 人工强制通过（覆盖视觉误判）
  pc_image        pc_result_id(PK), image_bytes   —— 每张 PC 检测一张图（1:1）
  wd_result       id, employee_id, battery_id(UNIQUE), produced_time, pass
  wd_detail       wd_result_id + wd_num(PK), 焊点坐标/电流/电压/功率/电阻/压力, result∈(OK,NG)

功能测试（按成品序列号）
  fc_result       id, employee_id, product_serial(FK→bc_assembly), produced_time, pass
                  —— 允许同一序列号多次；幂等键 UNIQUE(product_serial, produced_time)
  fc_detail       fc_result_id + step(PK), device, action, result

关键约束/索引（摘要）
  fk_bs/pc/wd_result_product_unit  battery_id → product_unit.battery_id
  fk_product_battery_model         product.battery_model_id → battery_model.id
  fk_product_part_product/part     product_part → product / part
  fk_part_unit_product_unit/part   part_unit → product_unit / part
  uq_fc_result_serial_time, ck_wd_detail_result, ck_battery_model_*, ck_product_part_qty
  idx_*_produced_time（bs/pc/wd）、idx_*_employee、idx_wd_detail_welding_time

================================================================================
5. 变更历史（时间线，均已执行）
================================================================================
(1) 设计评审（只评审、未改库）→ 固定工站语义、一测定终身、PC 无判定等决策
(2) production_db_migration.sql  列改名 + CHECK + UNIQUE
(3) grant_app_privileges.sql     应用角色 seakuda 授权
(4) create_fc_tables.sql         新增 fc_result / fc_detail
(5) optimize_schema.sql          索引 / NOT NULL / BIGINT / wd_detail 约束
(6) pc_image_migration.sql       PC 图像拆表（Phase1 建+拷；Phase2 删 image_bytes）
(7) fk_result_product_unit.sql   结果表 → product_unit 外键（更正早前误解）
(8) battery_model_migration.sql  拆出 battery_model（阈值/cell_count 从 product 移入；
                                 product 变成品定义；3 个工单改指成品）
    ※ 期间曾加 bs_result.pass + 视图 v_bs_verdict，后确认 BS 无判定，**已撤销**
(9) deploy_ops.sh                运维：archive_mode=on / pg_stat_statements / 备份 cron
(10) product_part_migration.sql  新增 product_part(BOM)；part 改为型号目录(model_id→name)；
                                 part_unit 改为零件实例并挂 bc_assembly(product_serial)
                                 （去掉 UNIQUE(part_id) 与 product_unit_id）
(11) product_quantity_name_migration.sql  product_part.qty→quantity；product 增加 name(可空)
(12) product_subassembly_migration.sql  新增 product_subassembly(BOM 含子产品) 与
                                        unit_subassembly(装配含子 unit)，支持多级装配
(13) part_unit_product_unit_migration.sql  part_unit 改锚 product_unit.id（不再锚 bc_assembly.product_serial）
(14) comment_key_columns.sql     给 product_unit.id / battery_id、bc_assembly.*、
                                 bs/pc/wd_result.battery_id 加库内注释（只加注释，不改数据）
    ※ 同日应用侧：五个应用连接时显式设 `timezone=Asia/Kuala_Lumpur`（修时间戳整体偏 8 小时）
(15) timestamp_timezone_fix.sql  按上面的规则修正**存量**时间戳（1200 行：bs 53、
                                 pc 17、wd_result 10、wd_detail 1120）              ✅

================================================================================
6. 关键设计决策
================================================================================
  - 命名 snake_case；库 production_db；PG18；不迁移 TimescaleDB
  - BS = Battery Sorting，无 pass/fail（进表即通过）
  - PC = Polarity Check，无 Fail；force_pass=人工强制通过
  - 一测定终身：结果表 battery_id UNIQUE，不返修复测
  - product_unit = 成品实例（含 0/1 电池 + n 零件）；bc_assembly 1:1
  - 一个工单→一种成品型号，产出 n 个同型号成品
  - 产品的电池型号：`product.battery_model_id` = 该产品**所用电池型号的唯一链接**（电池不进 BOM）。不需要电池实例表；不做 battery_unit(*_id)
  - battery_model（170000=BUB40-30、170004=BAT360-8）只作**型号/规格**，**不再作 product**；成品是装配出来的东西（905051 BUB、905021 48V Battery、901050 UPS…）
  - FC 挂 bc_assembly（按 product_serial）；FC 总在 BC 之后
  - part = 零件型号目录(id+name)；product_part = BOM(成品↔型号,含 qty)；part_unit = 零件实例(条码)，锚 product_unit.id
  - 一个 unit 两种身份：`product_unit.id`（零件/子装配/bc_assembly 用）与
    `product_unit.battery_id`（结果表用；电池由 BS 建行登记，BC 只挂印刷序列号）。
    这两列的语义已用 `COMMENT ON COLUMN` 写进库里（db/sql/comment_key_columns.sql），
    不再只靠记忆
  - 时间戳：列一律 timestamptz；**服务器保持 Etc/UTC**，五个应用都在连接时显式
    `-c timezone=Asia/Kuala_Lumpur`（应用写的是本地墙钟时间，不设就会整体偏 8 小时；
    cron/看板用服务器 now() 时尤其要对齐）
  - 不做的：审计列、employee 停用标记之外的可选项、阈值版本化

================================================================================
7. 运维基建现状
================================================================================
已做（deploy_ops.sh 已运行）：
  - PostgreSQL：archive_mode=on、archive_timeout=300s、
    shared_preload_libraries=pg_stat_statements、log_min_duration_statement=500ms
  - 备份脚本 + cron（每日 23:59 pg_dump；每周日 23:59 pg_basebackup）
  - WAL 归档目录 /var/backups/postgresql/wal
待补：
  - ⚠️ 补跑首次备份：sudo /usr/local/bin/backup_production_db.sh
     （deploy_ops.sh 第 7 步当时因"以 postgres 调备份脚本"失败）
  - NTP(chrony) 未配
  - 备份建议再异地（rsync/scp 到别的机器）
参数：8GB 内存下沿用现值，暂不调（升级硬件再按 ops_setup.md 调）

================================================================================
8. 待办 / 下一步
================================================================================
[已解决] 应用代码改造：PC 已读写 pc_image、BS/PC/WD 均已使用 produced_time
         （2026-10-05 三个 app 仓库的 "DB schema update" 提交完成；2026-10-06 合并入 monorepo）
[已解决] 时间戳时区：五个应用连接时显式设 Asia/Kuala_Lumpur；存量 1200 行已按同一
         规则修正（2026-10-07，改动前备份 backups/backup_pre_timezone_fix.dump）

[高] 🔐 轮换 postgres 口令（迁移时临时设过，且与 seakuda 相同）
     —— 明文口令仍留在 git 历史与旧的四个 GitHub 仓库中，唯一真解是轮换
[中] 运维：补跑首次备份；配 NTP；确认归档计数增长
[中] 看板：跑 dashboard_readonly_role.sql + ops_metrics.sql；装 Grafana/Metabase
[中] 时间戳偏移对齐后，再核对一次看板/运维指标的取值窗口
[低] fc_detail 补测量字段；约束/序列名 "1" 后缀清理；FC 工站尚无对应应用

================================================================================
9. 常见坑 / 经验（都踩过）
================================================================================
  - 贴 SQL 到 psql 时，别把 shell 命令（sudo ...）一起贴进去
  - crontab 里 % 要写 \%（如 $(date +\%F)）
  - ALTER/DROP 需要表 owner（postgres）；seakuda 不是 owner
  - CREATE TABLE IF NOT EXISTS 不更新已存在的表 → 改结构用 ALTER
  - sudo -u postgres psql -f ~/x.sql 会 Permission denied（postgres 进不了家目录）
    → 用 `< x.sql` 重定向，或把脚本放 /tmp
  - sudo -u postgres /path/script.sh 会让脚本以 postgres 运行；
    脚本内若又写 sudo -u postgres 会失败（postgres 不在 sudoers）
  - 别把 .md 当 .sh 脚本跑
  - 无表权限时 information_schema.columns 返回空 → 用 pg_attribute/pg_constraint

================================================================================
10. 快速命令
================================================================================
看表/约束/索引
  \dt
  SELECT conrelid::regclass, conname, pg_get_constraintdef(oid) FROM pg_constraint
   WHERE connamespace='public'::regnamespace ORDER BY 1,2;
  SELECT tablename, indexname FROM pg_indexes WHERE schemaname='public' ORDER BY 1,2;
手动备份
  sudo /usr/local/bin/backup_production_db.sh
归档状态
  SELECT archived_count, failed_count, last_archived_time FROM pg_stat_archiver;
慢查询
  SELECT query, calls, mean_exec_time FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 20;
从零部署
  psql -d production_db -f db/sql/schema.sql   # 用 db/sql/ 下的 schema.sql
================================================================================
