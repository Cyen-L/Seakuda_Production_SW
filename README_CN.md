[English](README_ENG.md) | 简体中文

================================================================================
 Seakuda 产线数据中台 —— 总纲 / 索引 (README)
================================================================================
最后更新：2026-11-03
本仓库是「电池组装产线自动化测试数据中台」的 monorepo：
  apps/  七个工站桌面应用 + BTS（各自独立打包发布）
  db/    数据库工程资料（文档 / 建表与迁移脚本 / 运维 / 看板）
本文件是总纲与索引；细节见 db/docs/ 下各文档。各站操作员 / 工程师手册在 `User Manual/`（Word .docx，一站一本）。

一句话现状：
  生产库 production_db（PostgreSQL 18）结构已完成评审、优化，并于 2026-10-07 统一为
  **item + composition**（一个实物一条 item；"谁在谁里面"带时间、只增不改，返修可追溯）；
  七个应用已改造以匹配（含 BC 装配站、电池扫码规则、HiPot 站与 FT 功能测试站）。
  2026-10-20 起加了 **revision 台账**（每行结果记下它是在哪次发布下测出来的），
  并把"怎么测"的设置从库里搬进软件（`shared/`）。
  工作重心自 2026-10-22 起在 **FT 站**：PCBA 离线模式、SCRIPTING/STM32 烧录、
  程序级 `devices.csv`、Modbus 继电器板、等人操作的步骤类型。
  剩下的主要是「上线（重新打包部署 + 各工站机器上的 config.ini 换 seakuda_<站>）」、
  「BS 离线队列 product_unit.csv → item.csv 改名」与「看板落地（Grafana 已在跳板机跑，
  Metabase 仍未建看板）」。

================================================================================
1. 目录结构
================================================================================
Seakuda_Production_SW/            （monorepo，根目录为 git 仓库）
├─ README_CN.md         本文件（总纲 + 索引 + 关键信息，中文版）
├─ README_ENG.md        英文版（English version）
├─ requirements.txt     统一环境依赖（七个应用 + BTS 共用；build.bat 打包与源码运行都用它）
├─ .gitattributes       换行规范（文本 LF / Windows 脚本 CRLF）
├─ build.bat            一键构建八个应用（或单个：build.bat main|bs|pc|wd|bc|hp|ft|bts）
├─ shared/              跨应用共享代码：activity_log.py（CSV 日志写入器）、serials.py（序列号
│                       规则）、battery_specs.py + data/battery_spec.json（电池规格/限值）、
│                       release.py（把"该站的设置 + 随包文件"编成指纹，与 revision 台账比对）
├─ apps/                七个工站应用 + BTS（统一用根目录 env/ 构建，见 build.bat 与 requirements.txt）
│   ├─ SkSB_Main/       全库通用 CRUD 管理界面（含 "Create" 向导、"Trace" 全库追溯树、
│   │                    "Work Order" 工单页、"Tables" 页下拉选表、"Tools" 页（FT 导入（含 PCBA）、
│   │                    BS/WD/PC/FT/HP 结果导出、整表导出）、表页与工单页导出 CSV、
│   │                    Change Work Order（连同在装电池一起换工单）、
│   │                    Delete Linked Unit（删除整机及其测试、解开全部子件））
│   ├─ SkSB_BS/         电池分选（Applent AT526B；旧的远端仓库名为 AT526B）
│   ├─ SkSB_PC/         极性检查（视觉；检测后端可替换，config.ini [detection] method）
│   ├─ SkSB_WD/         焊接数据（解析焊机 Excel 并上传）
│   ├─ SkSB_BC/         BC 装配（扫条码把零部件映射起来并分配序列号）
│   ├─ SkSB_HP/         HiPot 电气安全测试（两站 hipot/ground；参数在 config.ini；离线可跑）
│   ├─ SkSB_FT/         FT 功能测试（跑一份测试程序表；连接状态面板 + 进度/步骤表）
│   └─ BTS/             电池测试站（FT 测试引擎的来源）。**整个目录被根 .gitignore 忽略、
│                       不在 git 里**，所以 clone 出来没有它；build.bat all 只在它存在时才构建
├─ release/             打包产物（由根 build.bat 生成；已 gitignore）
├─ User Manual/         操作员 / 工程师手册（SkSB_BS / PC / WD / BC / HP / FT / FT_Engineer /
│                       Main 八本 .docx；SkSB_Main.docx 即 Production DB Manager 手册）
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
【apps/】（七个工站应用；每个含 config.ini.example，本地 config.ini 不入库）
  SkSB_Main/    通用 CRUD 管理（schema 无关，启动时 introspect 库结构）+ 建记录向导
                + **Trace 页**：整个库铺成一棵可展开的树 —— 工单 → 成品 → 零件/电池
                （composition 活行）→ 电池的 BS/PC/WD 结果（可再展开到逐电芯 / 每个
                焊点 / PC 图片）、零件与单位的 FT 结果、单位的 HP 结果；没装进任何成品的
                实物归到 "(not built into a unit)" 分组。按序列号（或工单号）搜索定位并
                铺开路径；树**懒加载**（展开一层查一层）
                + **Work Order 页**：选一个工单，把它的序列号（BS 分选的电池、BC 装配的
                成品）连同装在这些成品里的子件一起列成一张表；每站一列（Battery Sorting /
                Polarity Check / Welding / Barcode Linking / Functional Test / PCBA Test），
                单元格是"最近一次结果 + 时间 + 关键读数"，勾选框决定显示哪几列。板件的
                PCBA 结果写在板件自己没有 work_order，所以必须把子件也列成行才看得见
                + **FT 结果导出**（Create 页底部 `Export FT results...`）：三级联动筛选 ——
                先选 work order（默认空、只有这一栏可用），product 随所选工单只列它有 FT
                记录的型号，test type 再随所选型号列出它实际用到的类型；每级都有
                `(all ...)` 可选。板件没有工单（PCBA 结果写在板件的 item 上），所以要把
                product 选到 410141 这类型号，得先选 `(all work orders)`。另有一个默认关闭
                的生产日期区间 tick。导出时在程序目录下新建 `export_<日期>_<时间>` 文件夹，
                **一次测试一个 CSV**，文件名 `<序列号>_<测试时间>.csv`；列固定为 Step /
                Tested At / Device / Action / Command / Step Result / 各测量列 / Test Item /
                Test Description / Info（测试仪的 Response 不导出）。没有任何匹配就报错，
                不建空文件夹
                + **Change Work Order**（Work Order 页 `Change WO...` 按钮，或 Tables→Item 表
                右键 `Change Work Order...`）：把一台成品（连同在装的电池 / 子装配）改到另一个
                `PROCESSING` 工单；目标只列 `PROCESSING` 工单，已装组件与零件不能单改，成品
                目标工单型号不符会被拒；单事务更新并写 Log（`Work order changed`）
                + **Delete Linked Unit**（Tables→Item 表右键；仅成品、属 PENDING / PROCESSING
                工单且仍有在装子件）：删掉整机及其全部测试结果（FT / HP / BI / BS / PC / WD）
                与 composition 历史行，子件保留在 item 里可再装；不可恢复，弹窗二次确认并写
                Log（`Linked unit deleted`）
                + 切到任一页都会自动重读该页的数据（表页的重读不写 Log，免得刷屏）
  SkSB_BS/      电池分选：连 AT526B，逐电芯测电压/电阻；离线队列 offline_store.py
  SkSB_PC/      极性检查：判"电芯在哪、极性对不对"。**检测后端可替换** —— config.ini
                `[detection] method` 选实现（默认 YOLO 权重在 weights/）；**method 写错就
                拒绝启动，绝不静默回落到另一个后端**（回落会让人以为在跑 A、实际跑的是 B）。
                "一个 pack 有几颗电芯、怎么算过"这类规则与后端无关，留在 shared 里。
                离线队列 offline.py；图像存 pc_image
  SkSB_WD/      焊接：扫焊机 Excel，按 products/*.json 布局匹配焊点后上传
  SkSB_BC/      BC 装配：扫**印刷成品序列号**(20 位，前缀是 product 型号且未被用过)
                → 按成品 BOM（bom_line）逐件扫 → **一条事务**建成品 item + 每装一件
                一行 composition。电池/子产品必须**已是 item**（BS / 更早的 BC 登记）、
                并且和零件一样**不能正装在别的成品里**（拆下来的可再用）；零件条码首次扫到时
                顺带建 item。
                BOM 表 **4 列 Kind / Model / Name / Serial Number**：**第一行是这台成品**（扫上成品号就
                填进它的 Serial Number），之后每个零部件位置一行（要 3 件就 3 行），**整行**按状态上色
                （有序列号浅绿、还缺浅红）。成品号扫进来时先查库：**不是成品** → 新的一台从头扫；
                **已经是成品** → 走续做 / 返修，把它已装的件显示出来，一个不缺就提示"已组装完成"。
                序列号规则在库里（serial_rule），本工站的 config.ini [serial] 只做**覆盖**
                （非 0 才生效，0 = 用规则）；"成品用哪颗电池"由视图 model_battery 递归回答
                config.ini **[ui] mode** 选 Run 界面：`simple`（**默认**；上 Input / 下 Scan
                两个 panel，Scan 按所选工单成品的 BOM **每个零部件位置一个 Textbox**，换工单就增减；
                每个框只收**该框型号**的码，所以不用靠序列号里的型号去猜扫的是哪件；框里按 Enter
                验证，对了光标跳下一个框、**最后一个框的 Enter 就是 Save**，错了清空当前框、光标留在原处、
                原因显示在状态栏）或 `classic`（旧的那套：单个扫描框走完成品号 + 每个零部件）
                config.ini **[labels]** 能把某个型号在**这台机**上显示成别的名字（型号 id = 显示名；
                查不到的用库里的 model.name，只作用于 BOM 里的件名/成品名，纯显示）。**别改库里的
                model.name**：SkSB_PC 拿它比 `EXPECTED_BATTERY_MODEL`、SkSB_WD 拿它选
                `products/*.json` 布局，改库会打断这两站
                断网：**没有离线队列**（要查库才能校验一个码）；Run 页**挂起**——已扫的码和手上的成品原样保留、
                只是停收扫描，`DataStore` 每 60s ping，通了自动**接着做**并重载员工/型号（**工单列表故意不自动
                重载**，否则会重建 session 把成品丢掉）；保存中途断网则保留整套扫描，联网后按 Save/Enter 重试
  SkSB_HP/      HiPot：扫成品序列，串口把测试仪切 MANU、选 step 并把参数（mode / 电压或
                电流 / 上限 / 时长）写进去（同一 app 上两站：hipot 一步 / ground 同一步
                两次），写 hp_result + hp_detail。**不建 item**：只认同已注册的成品（BC 先跑）。
                **离线优先**：缓存 + 上传队列，断网照跑并入库

  SkSB_FT/      FT 功能测试：跑一份测试程序表。**发布包按程序拆开**（2026-12-09 起）：
                一个包只带一个型号的一个 test_type，**文件夹**名是
                `Seakuda Functional Test - <TestType> - <Model> - Rev<N>`
                （例：`Seakuda Functional Test - PCBA - 905051 - Rev1`），里面的 exe
                仍叫 `Seakuda Functional Test.exe`。工程师包 `Seakuda Functional Test - Eng`
                由 `build.bat eng` 单独生成（全部程序，见下文）。
                包里的 `variant.ini` 写明 test_type / model / revision，由
                `apps/SkSB_FT/variants.csv` + `build.bat ft` 生成；`config.ini` 只剩
                数据库、设备、[ui] 与 [bench]。exe 旁的 `version.txt` 写着 VERSION、
                REVISION（该程序的号码）、Built 日期与完整 changelog；工站从它读
                revision，窗口标题只显示 revision。
                revision 进了文件夹名，所以旧版本的包不会被覆盖（`release\` 里按版本留存）。
                程序路径由 variant 的 test_type + model 推导：
                    apps/SkSB_FT/test_step/<test_type>/<model>/
                        test_step.csv   步骤表（BTS 那套 Step/Enabled/Device/Action… 格式）
                        limits.csv      PassCriteria 按名字引用的限值（**已补齐**）
                        devices.csv     可选：这个程序自己的设备声明
                        *.png / *.bmp   VISUAL_CHECK 之类步骤要显示的图片
                `test_type` 是 `PCBA`（测零件）、`Functional`（测成品）或两道终检工序
                `Final_First` / `Final_Second`。
                **PCBA = 整站离线**：PCBA 变体会自动关掉数据库 —— 员工/工单不记录、
                序列号免查库、每块板一份 CSV 落 `data\pcba\`。Functional 才连库，
                写 `ft_result` + 每步一行 `ft_detail`，并有离线队列兜底：员工与成品
                item 缓存在 `data\employee.csv` / `data\item.csv`（每 5 分钟刷新），
                断库时扫描序列号从缓存解析，结果继续排队、恢复后自动上传；缓存没有
                该序列号时会提示先联网刷新缓存。
                Run 页三个面板：Connection（程序用到的每个 Device 一行，连上浅绿、没连浅红）、
                Current Product & Operator Info（员工只列 `ft_access` 且有 active；扫/填序列号
                回车按 `item.serial` 反查）、进度条 + Test Steps 表（PASS/FAIL/NA 行色）。
                `[bench] connection_check = false` 表示这台在台架上调试（未全绿也能 Start、
                操作员记 BENCH、序列号免验、结果落 `result\`），出产线前必须改回 true。
                **每 5 秒**自动补连缺失设备并逐个"测试连接"（仪器要继续答 `*IDN?`、
                MCP2221 要 0x08/0x55 真的回一个字节），**测试进行中暂停**免得和步骤抢串口。
                设备类型分四路：SCPI 仪器（VISA/串口，答 `*IDN?`）、LCD 与 GSC（命令驱动的板子，
                凭 USB VID:PID 认，**绝不发 `*IDN?`**）、RLB 继电器板（HID 按 serial / Modbus RTU
                按 COM 口，共用一个类型按端口分派）。`devices.csv`（程序级）与 config.ini
                `[devices]`（工站级）都能钉死地址，**写了地址就是钉死，发现阶段不许用同类设备顶替**。
                步骤类型除 QUERY/WRITE/TOGGLE 外，还有会停下来等人的 CONFIRM / INPUT /
                VISUAL_CHECK / WAIT_DEVICE（按 VID:PID 轮询等板子插上）/ BUTTON_CHECK，
                SERIAL_QUERY（只读不写：从设备自己一直 print 的 `key=value` 行里取一个
                字段，Command 写字段名，组与组之间的噪声行自动跳过；旧表里写作
                CHECK_OUTPUT，两种拼写都认），
                以及 SCRIPTING（进程内 exec `scripts\<name>.py`，两个 STM32 烧录脚本在此）
                与 HEX2BYTE（造原始二进制帧再由 WRITE 发出）。
                **每次 Start 都重读程序文件**，结构变了就拒绝这次起跑。
                测试引擎是从 BTS（`apps/BTS`，2026-11-06 起已入 git）移植裁剪的：只实现
                该程序用到的 Action，表里写了别的 Action 会在**加载时**就拒绝并说明。
                序列号有两套动作，按芯片分开：`WRITE_SERIAL` / `READ_SERIAL` 写 TI 电量计的
                `0x0070` manu data（Device 写 `MCP:0x55`/`MCP:0x08`，长度 = payload + 4）；
                `DSP_WRITE_SERIAL` / `DSP_READ_SERIAL` 走 DSP（`MCP:0xb`）的 0xB1 帧
                （`[0xB1][flags][len][SN][CRC-8]`，等 0xB3 的 busy/ok/error）。`flags`
                就是覆盖开关：`0x00` 遇到已有别的号会被拒（`0x03 0x0E`），`0x01` 才覆盖，
                所以旧号不同时带 `0x01` 并在结果里注明 `replaced '旧号'`。成败以
                `0xB2`/`0xC0..` 回读为准——这颗 DSP 单次读偶发 `0x0000`/`0xFFFF`，
                回读与读取都会自动重试；`0x1C` 那 22 字符（UPS 看到的那份）只记录不判定。
                **工程师包是 FT 自己的 engineer 包**：`build.bat eng`（兼容 `ft-eng`）打出
                `Seakuda Functional Test - Eng`（入口 `main_eng.py`）。它和操作员站共用一套
                FT 引擎与全部程序，但界面是独立的 PyQt5 工程师页面：Connection /
                Configuration / Run / Status / Manual / History / Log，按钮与输入沿用原 BTS；
                Run 页有 Debug Mode（From Step，每步暂停 Next / Stop / Exit Debug Mode），
                完全不连库，每次运行写 `result\<serial>-<时间>.csv` 并追加 `result\history.csv`。
                BTS 保留为独立工具（`build.bat bts`，`Battery Testing Software`）。
                revision 按程序各自发号（台账 station = `ft-pcba-905051`），
                `db/ops/register_revision.py <程序码> --release release\<包名>` 登记。

【db/docs/】
  production_flow.md       **产线流程与限制**（先看这份：各工站做什么、有哪些不能破的规矩）
  PROJECT_NOTES.txt        项目交接笔记：背景、决策、变更史、踩过的坑、命令速查
  ENGINEER_GUIDE.txt       工程师手册：从零部署、备份、恢复(PITR)、监控、FAQ
  PostgreSQL.txt           最初那份手写建表 DDL（15 表）+ Installation + V3.0 方案
                           ⚠️ 只作历史；权威 DDL 是 db/sql/schema.sql
  ops_setup.md             运维基建：备份三层 / WAL 归档 / chrony 对时 / 参数
  dashboards_setup.md      看板部署：Windows 装 Grafana + Metabase、连库、导入
  battery_model_proposal.md 电池型号拆分的设计依据（**已实施**，随后又被 item 化取代）
  burn_in_feed.md          Burn-In 结果入库的**对外接口说明**（英文，给维护 BI 软件的同事：
                           连接与时区、两张表逐列映射、事务式写法、待确认口径）

【db/sql/】  （要建/重建库看 db/sql/README.md，那里有实测过的五步）
  README.md                脚本索引 + 从零重建步骤
  schema.sql               全库结构（18 张业务表 + 1 个视图，权威 DDL；**生成的，别手改**）
  regenerate_schema.py     重新生成 schema.sql（pg_dump 输出 → 去掉 legacy_* 与 psql 元命令）
  seed_master_data.sql     主数据：model / bom_line / employee / work_order
                           （**不含**生产数据）
  grant_app_privileges.sql 给应用角色 seakuda 授权（ALL TABLES + 默认权限）      ✅
  station_roles.sql        六个工站各一个最小权限角色 seakuda_bs/pc/wd/hp/bc/ft     ✅
                           ＋ 外部 Burn-In 软件的 seakuda_bi（只读 employee/item/bi_result，
                           只写 bi_result/bi_detail，无 UPDATE/DELETE）              ⬜
                           （2026-10-15 已建号 + 设口令，自检 0 行；每站只读、只写自己代码
                           真正用到的表，逐条 GRANT 都注明对应文件行号；只有 seakuda_wd 拿到
                           wd_result 的 UPDATE 与 wd_detail 的 DELETE；SkSB_Main 是通用表
                           编辑器，继续用 seakuda）
  preflight_checks.sql     只读数据预检（8 条；迁移前 / 改完主数据后都能跑）
  dashboard_readonly_role.sql  建看板只读角色 dash_ro（幂等；口令用 -v 传入）      ✅
  metabase_app_db.sql      建 Metabase 应用库 metabase_app + 角色                    ✅
  ops_metrics.sql          趋势指标表（供 Grafana 画曲线）                        ✅
  ops_dashboard_tables.sql 运维看板四张表（backup health/query calls/os metrics/host state） ✅
  migrations/              **历史迁移**，全部已在 production_db 执行过
     production_db_migration.sql / optimize_schema.sql / pc_image_migration.sql /
     fk_result_product_unit.sql / battery_model_migration.sql / create_fc_tables.sql /
     product_part_migration.sql / product_quantity_name_migration.sql /
     product_subassembly_migration.sql / part_unit_product_unit_migration.sql /
     comment_key_columns.sql / timestamp_timezone_fix.sql / item_model_migration.sql /
     serial_rule_and_dates_migration.sql / bs_result_missing_cells_note.sql /
     model_battery_view_migration.sql
     ft_tables_migration.sql  建 ft_result / ft_detail（DROP 掉空的 fc_*）        ✅
     burn_in_tables_migration.sql  建 bi_result / bi_detail（外部 Burn-In 软件直连） ⬜

【db/ops/】
  deploy_ops.sh            一键部署 备份/WAL归档/监控（自包含）      ✅已运行
  backup_production_db.sh  每日 pg_dump 备份脚本（production_db + metabase_app）
  check_backup_health.sh   备份链健康检查（dump/base/WAL/归档失败/磁盘）  ✅
  restore_drill.sh         把最新 dump 恢复到临时库做演练，不碰生产      ✅
  install_backup_checks.sh 安装上面两个脚本 + cron（幂等，不重启 PG）    ✅
  sync_backup_offsite.sh   异地镜像模板（还没有异地设备，未装 cron）      ⬜
  chrony-seakuda-lan.conf  给 192.168.100.0/24 供时的 chrony 配置        ✅
  collect_ops_metrics.sh   趋势采集脚本（cron 每 5 分钟）             ✅
  install_ops_metrics.sh   装采集脚本 + cron（幂等）                     ✅
  collect_os_metrics.sh    OS 指标采集（df/free/load，cron 每分钟）     ✅
  collect_query_calls.sh   pg_stat_statements 按工站快照（cron 每 5 分钟） ✅
  install_ops_dashboard.sh 装上面两个采集脚本 + cron（幂等）            ✅
  register_revision.py     打印/写入一次发布的 revision 台账行：读 version.txt 的
                           REVISION/VERSION、git HEAD 与设置指纹；默认只打印，--apply 才落库

【db/dashboards/】
  grafana_datasource.yaml  Grafana 数据源 provisioning（uid=prod-db）  ✅模板
  grafana_ops_dashboard.json  Grafana 运维看板（恢复 + 数据流动 + DB 健康 + 主机在线） ✅
  grafana_production_overview.json  Grafana 生产总览（固定口径，14 面板） ✅
  metabase_queries.sql     Metabase 业务查询（单电池/单产品追踪等）      ✅
  jumpbox/                 跳板机安装包模板与逐步说明                   ✅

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
    **工站最小权限（2026-10-15 已执行）**：`db/sql/station_roles.sql` 建六个角色
    `seakuda_bs/pc/wd/hp/bc/ft`，每站只读、只写自己代码真正用到的表（逐条 GRANT 都注明
    了对应文件的行号），只有 `seakuda_wd` 拿到 `wd_result` 的 UPDATE 与 `wd_detail` 的
    DELETE（WD 重传同一颗电池时会覆盖头行、整批重插明细，是全库唯一需要改行的站）。
    `SkSB_Main` 是通用表编辑器，没有最小权限形态，继续用 `seakuda`。
    **已在服务器执行，仓库里各站 config.ini 的 user 已改；各工站机器上那份待部署时一并改**
    —— 见 §8 待办。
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
4. 当前库结构（26 张表 + 1 个视图）
================================================================================
表数口径（2026-12-09 从 schema.sql 数出）：
    18 张业务表    model / bom_line / employee / work_order / revision / item /
                   composition / bs_result / pc_result / pc_image / wd_result /
                   wd_detail / ft_result / ft_detail / hp_result / hp_detail /
                   bi_result / bi_detail
     6 张运维表    ops_metrics / ops_backup_health / ops_query_calls / ops_os_metrics /
                   ops_host_state / ops_station_state（后者等跳板机换上新探针后删除）
     2 张待删      battery_spec / serial_rule —— 应用已改读 shared/，
                   drop_master_config_tables_migration.sql 写好、等各站换新程序后执行
     1 个视图      model_battery
下面逐张说明业务表与那两张待删的；ops_* 见 §2 的脚本条目与 §7。

目录（型号）—— 一个表装下零件 / 电池 / 成品
  model        id, name, kind∈(part,battery,product)
               —— **型号目录**。id 就是序列号前 6 位，kind 决定它属于哪一类。
                  零件 410067 PCBA(BUB)…｜电池 170000 BUB40-30、170004 BAT360-8
                  ｜成品 905051 BUB、905021 48V Battery、901050 UPS、901155、
                    902011、902012、902051
  bom_line     parent_model_id, component_model_id, quantity(复合PK)
               —— **规格 BOM**：某型号由哪些型号、各几个组成。**电池也是一行**，
                  不再是 product 上的一个特例列

不在库里（随软件的设置）
  serial_rule  → shared/serials.py：part 6/16、battery 6/14、product 6/20 是常量；
                 某工站确有本地差异时在它自己的 config.ini [serial] 里覆盖（0 = 不覆盖）
  battery_spec → shared/data/battery_spec.json：每个电池型号的 cell_count 与
                 电压/电阻上下限。BS 用它判定，PC 只取 cell_count
               —— 这两样是**怎么测**，不是**产出了什么**；放软件里，改一次就是一次发布，
                  结果行的 revision_ver 才解释得了它（2026-10-20 从库里搬出）

派生（视图）
  model_battery model_id, battery_model_id
               —— **某型号最终用哪颗电池**，顺着子成品往下递归（UNION，所以 BOM 有
                  环也不会转不出来）。901050 UPS → 170000 BUB40-30（经过 905051 BUB）。
                  没电池的型号没有行；一个型号最多一行（一个成品只装一颗电池）。
                  BS 的四处 + PC/WD 各一处都读它 —— **"电池在不在"这条规则只写一遍**

组织
  employee     id, name, bs_access, pc_access, wd_access, bc_access, ft_access, hp_access, active
  work_order   id, product_model_id(→model), status, created_time(默认当前时刻)
  revision     station + ver(PK), released_at, git_ref, settings_sha256, app_version, changes
               —— **一次发布 = 软件的某个版本 + 它跑的那套测试设置**（换软件、换步骤表、
                  改一行限值都要发新号）。**号码每站独立、从 1 起**：`(hp, 2)` 与
                  `(bs, 2)` 是两次不相干的发布，所以结果表 join 台账时必须写
                  `r.station = 'bs' AND r.ver = ...`。`git_ref` 指回那次交付的提交/tag，
                  `app_version` 是那版 `apps/<App>/version.txt` 的号码（2026-11-06 加，
                  10-20 那批为 NULL），`changes` 说明比上一版改了什么，`settings_sha256`
                  是设置的指纹（抓"改了没发版"）。登记用 `db/ops/register_revision.py`
                  （默认只打印、`--apply` 才写库）。**不存参数原文** —— 参数在构建与
                  config.ini 里，
                  代价见 `db/docs/revision_policy.md` §7；"参数搬进库"的方案见
                  `db/docs/test_settings_proposal.md`（未采纳）

实物 —— 一切有条码的东西都是 item
  item         id, serial(UNIQUE), model_id(→model), work_order_id(可空),
               registered_at, registered_by
               —— 零件实例（条码）、电池、成品**同一种东西**：电池在被装配前就由
                  BS 登记成 item，成品在 BC 分配印刷序列号时成为 item

组成关系 —— 谁在谁里面，带时间、只增不改
  composition  id, parent_item_id, component_item_id, installed_at, installed_by,
               removed_at, removed_by
               —— 装一次一行；**拆下来就填 removed_at**，履历保留，同一个件可以
                  再装进别的成品。部分唯一索引 uq_composition_live 保证一个件同一
                  时刻只在一个成品里

结果（bs/pc/wd 按电池序列号、hp 按成品序列号、ft 与 bi 按 item.id；一测定终身 = UNIQUE；
     后五张表都有 revision_ver：这一行是在哪个发布下测出来的，NULL = 该机制上线前的历史行；
     bi_* 例外：BI 软件在本仓库之外发布，没有 revision_ver，改记它自己的 bi_version）
  bs_result    id, employee_id, battery_id(UNIQUE, FK→item.serial), produced_time,
               voltage[], voltage_max/min/mean/range, resistance[], 同名统计, revision_ver
               —— **BS = Battery Sorting，无 pass/fail；能进表即通过**
  pc_result    id, employee_id, battery_id(UNIQUE, FK→item.serial), produced_time, force_pass,
               revision_ver
               —— PC 无 Fail；force_pass = 人工强制通过（覆盖视觉误判）
  pc_image     pc_result_id(PK), image_bytes   —— 每张 PC 检测一张图（1:1）
  wd_result    id, employee_id, battery_id(UNIQUE, FK→item.serial), produced_time, pass,
               revision_ver   —— 重传同一颗电池时这一列随 pass 一起被覆盖
  wd_detail    wd_result_id + wd_num(PK), 焊点坐标/电流/电压/功率/电阻/压力, result∈(OK,NG)
  ft_result    id, employee_id, item_id(FK→item.id), test_type(PCBA/Functional),
               produced_time, pass, revision_ver
               —— 允许同一台多次；幂等键 UNIQUE(item_id, produced_time)
                  **挂 item.id，不挂 item.serial**：测试程序印在报告上的号码有时会丢位
                  （410141 少一位、905021/905051 只剩中间一段），只有 item 行可信
  ft_detail    ft_result_id + step(PK), tested_at, device, action, command, result,
               measurement_items/values/units, lower_limits, upper_limits, response,
               info, test_item, test_description
               —— 测试程序那一行日志整行入表。测量列是**文本**：一步可能报几个值
                  （逗号/分号分开），而且测试程序怎么写就怎么存（如 4.505972E+01）
  hp_result    id, employee_id, product_serial(FK→item.serial), produced_time, pass,
               revision_ver
               —— 成品 HiPot 电气安全测试（SkSB_HP）；整机判定；允许同一序列号多次
  hp_detail    hp_result_id + step(PK：第几次 run), test_kind∈(ACW,DCW,GB), set_value,
               high_limit, measured_value, test_time, pass
               —— 每次 run 一行：set_value / measured_value / test_time 取自 `MEASure?`
                  回复（ACW/DCW 漏电流 / GB 接地电阻）；**high_limit 由 station 发的
                  `...:CHISet` / `...:RHISet` 那一行推出**（测试仪不回显限值），
                  program 里没写限值就存 NULL
  bi_result    id, employee_id, item_id(FK→item.id), produced_time, finished_at, pass,
               bi_version
               —— Burn-In（老化）结果；**不在本仓库跑**：同事的软件直连生产库、用
                  `seakuda_bi` 写。跑完一次性写一行（`pass` / `finished_at` 同时给定，
                  `finished_at` 为 NULL = 没跑完）；允许同一台多次
  bi_detail    bi_result_id + sampled_at(PK), phase, cycle, run_status, 电压/电流/温度/
               SOC/SOH/容量/电芯 mV、BMS 的各状态字与 FC/FD/VDQ/EDV* 标志
               —— **一行一个采样点**（约 5 秒一条，一次跑几小时 = 上万行），所以键是
                  (bi_result_id, sampled_at) 而不是序号：采样不在固定网格上、时间就是顺序。
                  `phase` / `run_status` / 各状态字**故意不加 CHECK**，取值域由 BI 软件的
                  数据字典定义（见 `migrations/burn_in_tables_migration.sql` 文件头）
               —— **对方要照着写的那份接口说明在 `db/docs/burn_in_feed.md`**（建库参数、
                  逐列映射、事务式写法、待确认口径），改列时与迁移一起改

关键约束/索引（摘要）
  uq_composition_live      (component_item_id) WHERE removed_at IS NULL
                           —— 一个件同一时刻只能装在一个成品里
  fk_bs/pc/wd_result_item  battery_id → item.serial（结果挂"那件实物"）
  fk_ft_result_item        item_id → item.id
  fk_hp_result_item        product_serial → item.serial；uq_hp_result_serial_time(序列号,时间)
  fk_bi_result_item        item_id → item.id；uq_bi_result_item_time(item,开始时间)
                           —— bi_detail 键是 (bi_result_id, sampled_at)，同一秒两条会报错
  ck_model_kind、ck_bom_line_not_self
  ck_composition_window（removed_at ≥ installed_at）、ck_composition_not_self
  uq_ft_result_item_time、ck_hp_detail_test_kind（ACW/DCW/GB）、ck_wd_detail_result
  idx_*_produced_time（bs/pc/wd）、idx_*_employee、idx_wd_detail_welding_time、
  idx_item_model、idx_item_wo、idx_composition_parent/component

遗留
  （无）       迁移前的 9 张旧表（product_unit / bc_assembly / part_unit /
               unit_subassembly / part / battery_model / product / product_part /
               product_subassembly）在 item/composition 迁移时改名为 legacy_* 保留作
               回滚路径；**2026-10-20 已整批 DROP**（drop_legacy_tables_migration.sql）。
               删前快照：`backups/legacy_before_drop_20261020/`（6 张非空表共 87 行 CSV
               + RESTORE.md）+ 服务器每日 dump。库内不再有 legacy_*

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
(16) item_model_migration.sql    统一实物与组成：新增 model / battery_spec / bom_line /
                                 item / composition；9 张旧表改名 legacy_*（未删）；
                                 结果外键改指 item.serial；work_order.product_id →
                                 product_model_id（先在 migration_rehearsal 演练过）
    ※ 同日应用侧：BC 重写为 item/composition（电池不再是特例）；BS 写 item（离线队列
      product_unit.csv → item.csv）；PC / WD 改指 item / model；Main 向导改写
      model / bom_line；schema.sql 由迁移后的库重新导出
(17) serial_rule_and_dates_migration.sql  新增 serial_rule（序列号规则入库，BC 不再读
                                 config.ini）+ 按日统计的时间戳加**生成列**
                                 produced_on / welding_on / registered_on（本地生产日，
                                 不随查询者的会话时区变）                            ✅
(18) bs_result_missing_cells_note.sql  给 bs_result.voltage / resistance 写库内注释：
                                 空数组 = 那一行没有逐电芯数据（20 行历史遗留），
                                 **不要删**——BS 无判定，这一行就是"过了 BS"的证据，
                                 其中 4 行还挂着 PC 结果。只加注释，不动数据          ✅
(19) 应用侧：BS / PC / WD 只处理"**工单的成品 BOM 里含电池**"的活。BS 的工单列表按此过滤
     （缓存里带 has_battery）；PC 新增拒绝原因 `no_battery_product`；WD 开测前拒绝整批。
     理由：这三站的参数/布局/检测都来自电池型号，成品由 BC/FC 负责                ✅
(20) model_battery_view_migration.sql  新增视图 model_battery：某型号（含子成品）最终用
     哪颗电池，递归 CTE 只写一遍。起因：UPS 的电池在它的 BUB 里，单层 join 看不见，
     BS 因此列不出 UPS 的工单 —— 而 UPS 是要上 BS 的。BS 的四处 + PC / WD 各一处改读视图；
     (19) 那条规则随之从**直接**放宽成**递归**                                     ✅
(21) 应用侧：**BS 也验序列号了**（原先只有 BC 验）。扫进来的必须是**这个工单的那颗**电池：
     全数字、16 位、前 6 位是 kind='battery' 的型号，**且等于该工单成品所用的电池型号**
     （product.csv 新增 battery_model_id 一列，取自视图 model_battery；UPS 的工单要的是它
     BUB 里那颗）。验不过当场拒 —— 不再靠"前缀认不出就用工作单那颗电池"的兜底给错号码安
     身份。规则/型号目录/该用哪颗电池都随缓存同步（data/serial_rule.csv、model.csv、
     product.csv），**断网照验**；缓存还没这些信息时它明说，不放过去。校验代码从 BC 搬到
     shared/serials.py，两边共用一份。
     ※ 上传队列里早先排队的行仍走兜底：已经测过的数据，记在工作单那颗电池名下比拒收、
       永远卡在队列里更有价值。库里那 21 行手打号码（Testing*）就是这道检查上线前进去的
     （2026-10-14 追记：这 21 行已经清掉了，preflight_checks.sql 第 7 条现在报 0 行）  ✅
(22) hipot_tables_migration.sql  新增 HiPot 站（SkSB_HP）的两张结果表：hp_result（整机判定）
     + hp_detail（每步一行：ACW 漏电流 / GB 接地电阻），并给 employee 加 hp_access 列。
     成品电气安全测试按成品序列号挂 item.serial；**允许复测**（同 FC，UNIQUE 是
     (product_serial, produced_time)），与 BS/PC/WD 的"一测定终身"相反。
     ※ 应用侧：测试参数**现在写在 config.ini 里**：`[hipot]` / `[ground]` 各一节
       （`step` / `kind` / `program`，`[test] station` 选读哪一段）—— `program` 就是
       **发给测试仪的那几行 SCPI，逐行原样发出**；`MANU:EDIT:MODE <kind>` 由 app 按
       `kind` 生成（所以"测试仪跑的"和"结果记的"不会不一致），`MAIN:FUNCtion MANU` /
       `MANU:STEP n` / `FUNCtion:TEST ON` 也在 app 侧。这样**这个 app 没听说过的参数**
       （ramp time 之类）照样能配，不用改代码；数值用测试仪自己的单位（kV / mA / A /
       mΩ / 秒）。2026-10-15 之前参数硬编码在 app 的 `hipot.STEP_SETTINGS`，同日先挪成
       命名键、再改成现在的命令行形式；`kind` 也从 (ACW,GB) 扩到 ACW/DCW/GB，见 (32)。
       再从 `MEASURE?` 回复取 `<function>,<judgment>,<test voltage/current>,<measured>,<time>`
       （例 `GB,PASS,30.00A,050.2m ohm,T=001.0S`；**测量值在第 4 段**）。**同一份 app 上两站**，
       config.ini `[test] station` 选 `hipot`（一步，ACW 或 DCW）或 `ground`（同一步跑两次，
       中间提示操作员换 Setup）；端口也不配，枚举 COM 口发 `*IDN?`，认到 GPT-9804 就连它
       （2026-10-15 起：开机后每 5 秒轮询——连着的确认还在线，没连上的接着找）。      ⬜
(23) serial_length_default_migration.sql  serial_rule.length 的语义改了两点：
     ① product 从 **23 位改成 20 位**（印刷条码是 20 位；库里当时一条成品 item 都还没有，
        所以没有存量要对齐）；② **length = 0 表示"用默认"**（part 16 / battery 16 /
        product 20，值写在 shared/serials.py），CHECK 相应放行 0。
     ※ 应用侧：BC 的 config.ini **[serial] 从"死设置"变回**可用的**覆盖**（非 0 才生效，
       0 或不写就用库里的规则）—— 合并逻辑同样在 shared/serials.py 的 from_settings()，
       所以 BC / BS / HP 六站对"0"的回答完全一致。                          ✅
(24) battery_serial_14_migration.sql  **电池序列号是 14 位**（`<型号><9999><4 位序号>`），
     原本写着 16 是错的 —— 库里 10-01 及以前的电池本来就是 14 位那个形状。同时把 10 行
     多打了字符的记录改回来（id 55~64，`1700000026100008` → `17000099990008`，正好 14 位）。
     ※ 改 `item.serial` 会撞上 5 个 NO ACTION 外键（父子谁先改都不行），迁移里把它们
       临时设为 DEFERRABLE、改完恢复原样，schema 不变。
     ※ id 54（`1700040026100000`）是同一批的第 11 行，当时不在要求范围内；随后按确认
       补改，见 (25)。
     ※ 应用侧：默认值 shared/serials.py 的 battery 同步改成 14；BS / HP 的 serial_rule.csv
       缓存已刷新。                                                                  ✅
(25) battery_serial_14_id54_migration.sql  补改上一批漏下的那一行：item.id 54
     `1700040026100000` → `17000499990000`（连带 bs / pc / wd_result 各 1 行，同样的
     临时 DEFERRABLE 手法）。改完后**全库没有 16 位序列号了** —— 只剩 9 月那批手打的
     7 / 11 位试机数据（21 行，形状仍会被拒）。**2026-10-14 追记：这 21 行已清掉，库里
     152 个 item 全是合法序列号。**                                    ✅
(26) 应用侧（BC）：① 按 Enter 时**每个序列号都先查库** —— 成品**必须是新的**（原本就有），
     **零件不能正装在别的成品里**（原本没有；注意不是"查 item 里有没有这个序列号"，拆下来
     修好的零件要能再用，所以查的是 `composition` 里那行还没 `removed_at` 的活记录）。
     ② Run tab 的 BOM 表加了一列 **Serial Number**（显示该行已扫到的序列号），并按行上色：
     **齐了浅绿、还缺浅红**（一个要 2 件只扫了 1 件，仍算缺）。                    ✅
(27) 应用侧（BC）修 bug：**保存完一台后没有回到"扫成品序列号"那一步**（而是停在零件状态，
     且 `self.serial` 已清空）—— 所以第二台起不再要成品号，齐了去保存时 `serial=None`，
     被 `item.serial` 的非空约束挡下、报 null 错。现在每台都从扫自己的印刷序列号开始。 ⬜ 待重建
(28) 应用侧（BC）修 bug：**扫一颗"已经装在别的成品里"的电池，BC 照样收**。因为对电池/子产品
     只问了"这条序列号存在吗"（它们确实存在 —— BS 登记过），没问"是不是已经装在别处"。
     现在三种件问同一件事：`database.component_status(serial)` 一次返回**（是否已登记，
     是否正装在某个成品里）**，正装着的当场拒；`item_exists` / `part_installed` 两个旧函数
     随之删掉（留着只会让人再挑错那个）。                        ⬜ 待重建
(29) 应用侧（BC）BOM 表 **4 列 Kind / Model / Name / Serial Number**：
     - **第一行是这台成品**（kind=product），扫上成品号就填进它的 Serial Number；
     - 之后**每个零部件位置一行**（一个件要 3 个就 3 行，各自装自己的序列号）；
     - **整行**按状态上色：有序列号的浅绿、还缺的浅红（不再分格上色）；
     - Needed 列删掉 —— 行数本身就是"要几件"。
     另外成品号扫进来时先查库（`database.find_unit`）：
     - 这个序列号**还不是成品** → 照旧：新的一台，从头扫；
     - **已经是成品** → 续做 / 返修：把它已经装的零部件显示出来（浅绿），缺什么补什么；
       一个不缺就提示"已经组装完成"、并回到"扫下一台";
     - 保存时若这台已存在就**沿用原 item**，只补缺的行（`ON CONFLICT DO NOTHING`），
       不会重复建成品。                                                        ⬜ 待重建
(30) 应用侧（BC）Run tab **排版**：用两个可拖动的 panel 分区 —— **左边 Bill of materials**，
     **右边上下两块**：上面 **Input**（Employee + Work order + 当前成品），下面 **Scan**
     （扫描框 + **OK / Cancel** 两个按钮 + **信息框**）。OK 与按 Enter 等价；Cancel 丢掉这台
     已扫的东西、回到"扫成品号"重来。信息框是只读的多行文本，接替原来的单行状态栏
     （提示 + 报错往下追加，最新的在视野内）。                                    ⬜ 待重建
(31) ft_tables_migration.sql  FC 站改名为 **FT**（Functional Test），表也跟着改：
     `fc_result` / `fc_detail` → `ft_result` / `ft_detail`，`employee.fc_access` →
     `ft_access`，`ops_metrics.fc_rows` → `ft_rows`。两张旧表是空的（FC 站从没有过应用），
     所以直接 DROP 重建而不是改名。
     ※ 形状变了三处：① **外键挂 `item.id`** 而不是 `item.serial` —— 测试程序印在报告上的
       号码有时会丢位（410141 少一位、905021/905051 只剩中段），只有 item 行可信；
       ② 新增 `test_type`（PCBA / Functional，被测的是零件还是成品）；③ `ft_detail`
       从 4 列扩到 17 列，把测试程序那一行日志整行收进来（测量列是文本）。
     ※ 同时把 temp/ 下 60 个测试程序导出的 CSV 导了库：60 行 `ft_result` + 9130 行
       `ft_detail`（导入脚本 db/sql/import_ft_csvs.py，`produced_time` 取文件里最晚的
       时间戳、`employee_id` 记 'LOCAL'）。                                              ✅
     ※ 应用侧：Trace 页的工站标签与 `PRODUCT_STATIONS` 改成 FT、`fetch_fc_*` →
       `fetch_ft_*`（FT 按 item.id 查）；BS / HP 的 employee 缓存表头改 `ft_access`；
       Metabase 第 5 / 6 / 9 段、Grafana 的行数曲线、collect_ops_metrics.sh 跟着改。
(32) hp_detail_dcw_kind_migration.sql  `hp_detail.test_kind` 的 CHECK 从 (ACW, GB) 扩到
     **(ACW, DCW, GB)**：withstand 站现在可以跑 **DC 耐压**（起因见 (22) 的 2026-10-15
     追记 —— step 挪进 config.ini 之后，`[hipot] kind = DCW` 就得能记下来）。单位不变，
     DCW 的漏电流与 ACW 一样按 mA 记（列注释同步更新）。**只有 CHECK 和注释变，一行数据
     都没动，存量 ACW/GB 行照旧。**                                             ✅ 已执行
(33) 运维（2026-10-19，只动服务器与 db/ops，不动库结构）：
     - 核实备份确实在跑：15 份 dump、2 份 base backup、216 个 WAL，failed_count=0
     - 新增 `check_backup_health.sh`（每 6 小时）+ `restore_drill.sh`（每月 1 日），
       由 `install_backup_checks.sh` 装脚本和 root cron；恢复演练首次即通过
     - chrony 本就在对上游（stratum 3）；新增 `/etc/chrony/conf.d/seakuda-lan.conf`
       与 ufw 123/udp，让服务器给 192.168.100.0/24 供时
     - `sync_backup_offsite.sh` 写好但未启用：产线侧还没有异地设备              ✅
(34) 看板数据库侧（2026-10-19）：
     - `dashboard_readonly_role.sql` 改幂等、口令用 psql 变量传入，新增
       `GRANT pg_read_all_stats`（否则 Grafana 的慢查询/活跃会话只看得到自己的 SQL）
     - `ops_metrics.sql` 执行；`collect_ops_metrics.sh` 每 5 分钟采集
     - `metabase_app` 库/角色建好，Metabase 应用库不再用 H2
     - 跳板机离线包与安装说明在 `db/dashboards/jumpbox/`，
       实际安装包在 `db/dashboards/jumpbox/packages/`（已 gitignore）
     - Grafana 新增 `grafana_production_overview.json`（固定口径总览，14 个面板）；
       Metabase 查询扩到 13 条，补了 HP 明细/通过率、FT 失败步骤、WD NG Top    ✅
(35) 运维看板重构（2026-10-19）：
     - 新增 `ops_dashboard_tables.sql`：`ops_backup_health` / `ops_query_calls` /
       `ops_os_metrics`
     - `check_backup_health.sh` 改为每小时并把结果写库；`restore_drill.sh` 写 PASS/FAIL
     - 新增 `collect_os_metrics.sh`（每分钟）与 `collect_query_calls.sh`（每 5 分钟）
     - Grafana Ops 改为“备份恢复 + 各站写入/查询频率 + DB 健康”一屏；
       查询频率是 `pg_stat_statements` 按工站角色的 calls 代理，不是读取行数        ✅
(36) 修订管理（2026-10-20，脚本 revision_migration.sql）：
     - 新表 `revision` —— 发布台账：一次 revision = 某工站的一次 "软件 + 测试设置"
       整体发布；号码每站独立（`(station, ver)` 联合主键），`git_ref` 指回构建，
       `changes` 说明比上一版改了什么，`settings_sha256` 是设置指纹
     - 五张结果表加 `revision_ver`（bs/pc/wd/ft/hp）：每行结果写明它当时用的版本；
       **不加外键**（BS/HP 离线排队，未登记版本不能把测量卡死）、不改 NOT NULL
     - 五个工站改成读 `[app] revision`（WD 是 `[App]`，值是**整数**）并写入结果行；
       **没写或不是整数就不让开工**
     - 顺带补两处 employee 漏写：BS 登记电池 `item`、BC 建零件 `item` 时写
       `registered_by`（此前这两处是 NULL）
     - 文档：`db/docs/revision_policy.md`（发布流程 + 核对查询）；
       `db/docs/test_settings_proposal.md`（参数入库方案，**未采纳**，存档）
     - `db/sql/seed_revisions.sql`：首批 5 条台账（各站 2026-11-1，settings_text 是
       发布时配置段的原文 + 引用文件的 sha256；WD 段里的口令已打码）
     - `preflight_checks.sql` 第 8 条：结果表里有、台账里没有的版本                ✅
(37) 清理库结构（2026-10-20，脚本 drop_legacy_tables_migration.sql）：
     - DROP 9 张 legacy_*（item/composition 迁移的回滚快照）。删前把 6 张非空表共 87 行
       导成 CSV 存 `backups/legacy_before_drop_20261020/`（含 RESTORE.md），另有服务器
       每日 dump 兜底；`legacy_product_unit` 那 53 行是旧结构的最后一份副本
     - 随后 `VACUUM (ANALYZE)` 全库：此前 17 张表从没被 ANALYZE 过（reltuples = -1），
       现在业务表都已有统计信息
     - 顺带查清一条权限事实：库 production_db 的属主是 **seakuda**（表属主是 postgres），
       所以 seakuda 能 DROP 却不能 ALTER。见 station_roles.sql 末尾                  ✅
(38) 测试设置搬进软件（2026-10-20）：
     - `battery_spec` → `shared/data/battery_spec.json`（BS 的限值、PC 的电芯数），
       `serial_rule` → `shared/serials.py`（长度与前缀是常量，各站可 [serial] 覆盖）。
       理由：它们是**怎么测**；放库里就能在不发版本的情况下改限值，让历史
       `bs_result` 的含义被悄悄改写。搬进软件后 revision_ver 才解释得了那一行
     - 顺手去掉 PC 的 `EXPECTED_CELL_COUNT = 28` 硬编码（改读 spec），BS 也不再缓存
       `serial_rule.csv`（少一层离线缓存与失败模式）
     - `shared/release.py`：把「该站与机器无关的设置 + 随包文件」编成快照与 sha256，
       与 `revision` 台账比对；BS/HP 启动同步缓存时比对并向 Log 报警（不拦开工），
       `db/ops/check_specs.py` 可对任意站单独查
     - `seed_revisions.sql` 由 `shared/release.py` 生成（指纹覆盖各站设置与随包文件）
     - 删表脚本 `drop_master_config_tables_migration.sql` 已写好，**待各站换新程序后执行**
                                                                                     ⬜
(39) 设计审查后的修正（2026-10-20）：
     - **FT 补上离线队列**：它是唯一没有队列的站，库写不进去时一次跑完的
       `ft_result`/`ft_detail` 直接丢（只剩测试仪自己的日志）。现在整次运行落到
       `data/ft_result.csv` / `ft_detail.csv`，每分钟重试，传成功才出队
     - **结果表外键统一为"拒绝删除"**：`ft_result` / `hp_result` 原来是
       `ON DELETE CASCADE` —— 删一台成品会静默删掉它的 FT 与 HiPot 历史，而 BS 的电池
       反而删不掉。`result_foreign_keys_migration.sql` 把两处改成默认行为
     - **给 seakuda 降权**：库的属主原本是应用角色，导致它能 DROP 表（表属主却是
       postgres）。`db/ops/harden_roles.sql` 把库交回 postgres；`db/docs/PostgreSQL.txt`
       里两条明文口令已换成占位符（**历史里的仍需轮换**）
     - **FT 的指纹补全**：`[test]` 指向的步骤表与 `limits.csv` 现在按哈希钉住，
       否则"改了步骤表没发版"检测不到；`limits.csv` 目前缺失，指纹里如实记 missing
     - **PC 按 model id 而不是名字判定**（名字在目录里可改），三处关于同一颗电池的
       事实收敛为 id + spec
(40) 2026-10-22 ~ 11-02 的应用侧工作（**全部是应用改动，没有库结构变更**；
     逐条见 git log，这里只归类，细节在 db/docs/PROJECT_NOTES.txt §14 与各站 README.txt）：
     - **FT 站大幅扩充**（这一时期的主战场）：整站离线 debug 模式（不连库跑、结果落本地
       CSV）、PCBA 模式（test_type=pcba 自动关库、每块板一份 CSV）、步骤树与提示窗、
       会等人的步骤类型（CONFIRM / INPUT / VISUAL_CHECK / WAIT_DEVICE / BUTTON_CHECK）、
       SCRIPTING（进程内 exec scripts\*.py，含两个 STM32 烧录脚本）、HEX2BYTE 发原始二进制帧、
       程序级 devices.csv、RLB 继电器的 Modbus RTU 驱动（与 HID 合用一个类型按端口分派）、
       每次 Start 重读程序文件、显式地址＝钉死不许顶替
     - **修掉的 FT 缺陷**：同一台仪器被两个 token 并行探测导致健康检查 VI_ERROR_TMO；
       configparser 把 [devices] 键名小写使混合大小写的绑定永远匹配不上；
       GSC 板少一个换行（其余板都读换行，它也一样）
     - **SkSB_PC**：检测后端改成可替换（[detection] method，写错拒绝启动、绝不静默回落），
       "一个 pack 几颗电芯、怎么算过"这类规则收回 shared
     - **SkSB_Main**：表页分页（1000 行/页）、ops_* 表不列出、Trace 树的工单层改版
       （列出名下全部未装 item，已装走的按 "Assembled in <WO>" 分组）、工单按 created_time 排
     - **工程侧**：work_order 加 created_time 并补授各站读权限；六个站的 config.ini 全部
       纳入 git（含共用口令，用户已知情接受）；BTS 的打包并入根 build.bat（第八个 target，
       产物 release\Battery Testing Software\）；.qwen/ 排除在仓库外
(41) 2026-11-30 ~ 12-03 SkSB_Main 的界面改造（**纯应用改动，没有库结构变更**，细节见 git log）：
     - **Create 页**：`New employee` 打开 "Create New Employee" 弹窗 —— 上半是 ID / Name /
       Active（tick），下半是 `Station Access` 面板里六个工站的 tick（bs/pc/wd/bc/ft/hp）；
       未勾的工站写 FALSE 而不是留 NULL。`File → Import PCBA results...` 移到 Create 页
       底部（File 菜单随之删掉）
     - **Work Order 页（新）**：一个工单的序列号并排看各工站结果，见第 2 节
     - **切页自动刷新**：换到哪一页就重读该页数据（Trace 树原本就这样，现在表页与 Work
       Order 页同样）
(42) 2026-12-07 SkSB_Main 增加 FT 数据导出（**纯应用改动，没有库结构变更**）：
     - Create 页底部 `Export FT results...`：**三级联动** —— work order 默认空且只有它
       可用；选了工单后 product 才 enable，只列该工单有 FT 记录的型号；再选型号后
       test type 才 enable，只列该型号实际用到的类型。每级保留 `(all ...)`；
       `(all work orders)` 会把全库有 FT 记录的型号列出来（没有工单的板件 PCBA 从这才选得到）。
       另有默认关闭的生产日期区间（`ft_result.produced_on`）
     - 导出到程序目录下新建的 `export_<日期>_<时间>` 文件夹，**一次测试一个 CSV**，
       文件名 `<序列号>_<测试时间>.csv`（返修复测因此不会混在同一份文件里）；文件里只有
       step 级那 14 列，测试仪的 `Response` 不导出
     - 实现 `ft_export.py`（查询 / 按 run 分组 / 落盘）；`test_ft_export.py` 用假连接断言
       文件夹与文件名、列版式、以及"三个下拉全不选就不发任何筛选条件"（不连库）
     - 同日核对过：`905021031112612000101` / `…201` 的 `ft_result.revision_ver` 已经是 3
       （FT 台账里没有 2，`ft/3` 于 2026-12-02 发布），未改库

(43) 2026-12-09 Burn-In 站（BI）入库（库结构变更，`burn_in_tables_migration.sql`）：
     - 新增 `bi_result`（每次老化一行：操作员/被测机/开始与结束时刻/整轮 pass/软件版本）
       + `bi_detail`（**一个采样点一行**，约 5 秒一条），**没有 `revision_ver`**、
       **没有 `bi_access`**
     - **不在本仓库跑**：同事的老化软件直连生产库写，角色 `seakuda_bi` 只对这两张表有
       INSERT（无 UPDATE/DELETE，`bi_detail` 连 SELECT 都没有），各站自检脚本已把它算进
       白名单（`station_roles.sql` 第 8 段）
     - 与 FT/HP 的**形状差别**：detail 不是"每步一行"的工序日志，而是**时间序列**，所以
       主键是 `(bi_result_id, sampled_at)` 而不是序号——实测采样间隔 5 s 为主、夹 1/6/7/24 s，
       同一秒出现两条属于软件缺陷，要让它报错而不是静默丢一条
     - 取值域（`phase` / `run_status` / 五个状态字）**故意不加 CHECK**，归 BI 软件的数据
       字典管；`cycle`（跑 4 轮）也一样只存不约束。将来要收紧用
       `ADD CONSTRAINT ... NOT VALID` + `VALIDATE`，不动历史行
     - 跑完**一个事务**写完（先 header `RETURNING id`、再全部采样行），重发先按
       `(item_id, produced_time)` 查 header 判幂等——所以 `pass` 是 NOT NULL 且无默认值
     - 对外接口说明见 `db/docs/burn_in_feed.md`；已实测：重复 run 报 23505、超宽电压报
       22003、未知 `phase` 取值可插入、`bi_detail` 读回被拒（42501）
     - **未做**：`ops_metrics` 没有 `bi_rows`（曲线里看不到 BI）、`SkSB_Main` 单台履历
       还没并 BI、`dash_ro` 未授 `bi_*`

================================================================================
6. 关键设计决策
================================================================================
  - 命名 snake_case；库 production_db；PG18；不迁移 TimescaleDB
  - BS = Battery Sorting，无 pass/fail（进表即通过）
  - PC = Polarity Check，无 Fail；force_pass=人工强制通过
  - 一测定终身：结果表 battery_id UNIQUE，不返修复测
  - 一个工单→一种成品型号，产出 n 个同型号成品；**一个成品→一颗电池**
    （所以 `model_battery` 每个型号最多一行，BS 一次就能取到唯一那份参数）
  - 型号只有一种：`model`（id=6 位前缀 + name + kind）；电池的**规格随软件走**
    （`shared/data/battery_spec.json`，2026-10-20 从库里搬出）。
    电池型号（170000=BUB40-30、170004=BAT360-8）只是 kind='battery' 的型号，
    **不是 product**；成品是装配出来的东西（905051 BUB、905021 48V Battery、901050 UPS…）
  - 一个型号要用什么，写在 `bom_line`（零件、电池、子产品都是它的一行）
  - FT = Functional Test，结果写 `ft_result` / `ft_detail`；**挂 `item.id` 而不是序列号**
    —— 测试程序印在报告上的号码有时会丢位，只有 item 行可信；被测对象可以是成品，也可以是
    PCBA 零件（`test_type` 区分）；**允许复测**（同 HP，键是 (item_id, produced_time)）。
    `ft_detail` 是测试程序那一行日志整行入表，测量列是文本（一步可能报几个值）
  - HP = HiPot 成品电气安全测试，结果写 `hp_result` / `hp_detail`；**允许复测**（同 FT，
    键是 (product_serial, produced_time)）；不建 item，只认同已注册成品。**参数在 config.ini
    里**（`[hipot]` / `[ground]` 段：`step` / `kind` / `set_value` / `high_limit` /
    `test_time`，`[test] station` 决定读哪一段，2026-10-15 起从 app 挪出来）：把 mode、电压或
    电流、上限、时长写进测试仪，再开测、读判定。**离线优先**：
    缓存（员工 / 规则 / 型号 / 已注册成品清单）+ 上传队列，断网照跑、结果先入队后上传
  - 一个实物一条 `item` 行：零件实例、电池、成品**同一种东西**（BS 登记电池、
    BC 分配成品序列号）；"谁在谁里面"是 `composition`，**带时间、只增不改**——
    拆下来填 `removed_at`，履历保留，同一个件可以再装进别的成品
  - **修订（revision）= 软件 + 测试设置的一次整体发布**：换软件、换步骤表、改一行限值
    都要发新版本号（**每站从 1 起的整数**，`(station, ver)` 是主键），每行结果用
    `revision_ver` 写明它当时的版本。值放 exe 旁的 `version.txt`（`REVISION = n`；
    FT 按程序发号，打包时从 `variants.csv` 写入），窗口标题只显示这个 revision，
    **没写或不是整数就不让开工**——宁可当场停一分钟改，也不要写一行
    事后对不上任何发布的结果。台账在 `revision` 表：`git_ref` 指回构建、`changes`
    说明改了什么、`settings_sha256` 是设置指纹；**不加外键**（BS/HP 离线排队，未登记
    版本不能把已测出的数据卡在队列里）。流程与核对见 `db/docs/revision_policy.md`
  - 测试设置**运行时只读 config.ini**，不从库下发；"搬进库"的方案 2026-10 被产线否决，
    完整设计与否决理由存档在 `db/docs/test_settings_proposal.md`（含什么条件下值得重开）
  - 员工**六个工站都记**：结果表 `employee_id`、`item.registered_by`、
    `composition.installed_by / removed_by`；明细表不记（跟着头行走）
  - 电池不再是特例：它是 `bom_line` 里的一行（`model.kind='battery'`），
    `product.battery_model_id` 已退役；**返修**（拆件、换件、修好再用）由此成立
  - 时间戳：列一律 timestamptz；**服务器保持 Etc/UTC**，所有应用都在连接时显式
    `-c timezone=Asia/Kuala_Lumpur`（应用写的是本地墙钟时间，不设就会整体偏 8 小时；
    cron/看板用服务器 now() 时尤其要对齐）
  - **"产出了什么"进库，"怎么测"进软件**（2026-10-20 定）：型号目录、BOM、工单、员工、
    实物与结果都在库里；序列号形状（`shared/serials.py`）与电池规格
    （`shared/data/battery_spec.json`）随软件发布。理由是历史可解释：库里的限值能被
    在不发版的情况下改掉，而软件的版本就是 revision，`revision_ver` 因此真的能说明
    一行结果当时是怎么判的。某工站确有不同长度时，仍只在它自己的 config.ini
    `[serial]` 里覆盖（非 0 生效，0 或不写 = 不覆盖），各站跑同一段校验代码。
    「电池会不会装进这个成品」在视图 `model_battery`（顺着子成品递归 —— 单层 join 看不见
    UPS 的电池，它藏在 BUB 里）。
    「哪一天」用生成列 `produced_on` / `welding_on` / `registered_on`，**不要用
    `produced_time::date`** —— 后者会随查询者的会话时区给出不同的"天"（应用连的是本地
    时区，看板/psql 连的是 UTC）
  - 不做的：审计列、employee 停用标记之外的可选项。
    ※ 「阈值版本化」原在这条清单里，2026-10-20 起改为上面的 revision 机制 ——
      结果行只记版本号；参数原文不进台账（见 revision_policy.md §7），台账用 `changes` 说明改了什么
  - 图片**留在库里**（`pc_image.image_bytes`，2026-10-07 决定）：省掉文件系统与库两份
    存储的同步成本。代价是备份/恢复体积随图片长（约 49 kB/张），到量了再谈出库或归档

================================================================================
7. 运维基建现状
================================================================================
已做（deploy_ops.sh 已运行，2026-10-19 实测核验）：
  - PostgreSQL：archive_mode=on、archive_timeout=300s、
    shared_preload_libraries=pg_stat_statements、log_min_duration_statement=500ms
  - 备份脚本 + cron（每日 23:59 pg_dump；每周日 23:59 pg_basebackup）
    每日 dump 覆盖 production_db 与 metabase_app（Metabase 应用库）
  - WAL 归档目录 /var/backups/postgresql/wal
    实测：16 份 dump（production_db 1.1MB / metabase_app 1.0MB）、2 份 base backup、
    220 个 WAL，pg_stat_archiver.archived_count=220 / failed_count=0
  - 备份健康检查（check_backup_health.sh，cron 每小时 :20）：
    dump 年龄/大小/可读性、保留份数、base 年龄、归档失败增长、磁盘余量；
    日志 /var/log/pg_backup_health.log + syslog(tag pg_backup_health)
  - 恢复演练（restore_drill.sh，每月 1 日 03:17）：最新 dump 恢复进
    production_db_drill，核对表数/关键行数/composition 唯一性后删除；
    2026-10-19 首次演练通过（153 item、9130 ft_detail，与生产一致）
  - NTP：服务器用 chrony 对上游（stratum 3），并已给 192.168.100.0/24 供时
    （/etc/chrony/conf.d/seakuda-lan.conf + ufw 123/udp）
  - 看板数据库侧（2026-10-19）：dash_ro 已换口令并授予 pg_read_all_stats；
    ops_metrics 已建并每 5 分钟采集；metabase_app 已建
  - 运维看板数据（2026-10-19）：ops_backup_health（健康检查/演练写入）、
    ops_query_calls（pg_stat_statements 按工站快照）、ops_os_metrics（df/free/load）
待补：
  - 异地备份：还没有 NAS/备用机，sync_backup_offsite.sh 模板已就绪
  - 备机/流复制：没有第二台机器，暂不部署（单机故障仍需停机恢复）
  - 看板应用侧：db/dashboards/jumpbox/packages 离线包已生成，按
    db/dashboards/jumpbox/README.md 在跳板机装 Grafana/Metabase
参数：8GB 内存下沿用现值，暂不调（升级硬件再按 ops_setup.md 调）

================================================================================
8. 待办 / 下一步
================================================================================
[已解决] 应用代码改造：PC 已读写 pc_image、BS/PC/WD 均已使用 produced_time
         （2026-10-05 三个 app 仓库的 "DB schema update" 提交完成；2026-10-06 合并入 monorepo）
[已解决] 时间戳时区：五个应用连接时显式设 Asia/Kuala_Lumpur；存量 1200 行已按同一
         规则修正（2026-10-07，改动前备份 backups/backup_pre_timezone_fix.dump）
[已解决] 结构统一为 item/composition（2026-10-07，备份 backups/backup_pre_item_model.dump）

[高] 🚀 上线这套改动要一起做（库与应用必须同窗口）：
     1) 七个应用重新打包（build.bat），重新部署到各工站
     2) ~~BS 工站的 data/ 目录改名~~ **代码与仓库里的 data/ 已改完**
        （`offline_store.py` 的 `ITEM_CSV = 'item.csv'`，仓库 data/ 下就是 item.csv）；
        **只剩各工站机器上那份 data/**：若还叫 product_unit.csv，把文件名与表头改成
        `work_order_id,serial` 即可（列顺序不变，只是名字换了）
     3) 现场核对一次：BS 扫一颗电池能写进去、BC 能扫成品序列 + 电池 + 零件
     4) **HiPot 站上线**：~~跑迁移~~ **库侧已完成** —— hp_result / hp_detail /
        employee.hp_access 都已在 schema.sql 里（迁移 2026-10-09 执行、schema 已重导）。
        **剩现场**：给操作员 hp_access=TRUE、打包部署。测试仪端口**不用配** —— 开机后
        **每 5 秒轮询** COM 口发 `*IDN?`（没有 "Find Instrument" 按钮了），认到 GPT-9804
        就连它；**未连接时 Start 是禁用的**。config.ini 只需按需改 idn_match
     5) **各工站机器上的 config.ini**：`[database] user` 改成 seakuda_<站>（WD 的段名是
        [PostgreSQL]；SkSB_Main 保持 seakuda）。库里 6 个角色 2026-10-15 已建好，仓库里的
        config.ini 与 release/ 里的也已改好，**只剩工站机器上那一份**
[高] 🔐 轮换 postgres 口令（迁移时临时设过，且与 seakuda 相同）
     —— 明文口令仍留在 git 历史与旧的四个 GitHub 仓库中，唯一真解是轮换
[已解决] 运维 P0/P1（2026-10-19）：核实三层备份真实在跑（15 dump / 2 base / 216 WAL、
         failed_count=0）；装备份健康检查 + 月度恢复演练；首次演练通过；chrony 已对时并
         给 192.168.100.0/24 供时。**剩**：异地备份（无设备）、备机/流复制（无第二台机器）
[已解决] 看板数据库侧（2026-10-19）：dash_ro 幂等脚本 + pg_read_all_stats；
         ops_metrics + 每 5 分钟采集；metabase_app 库；离线包在 db/dashboards/jumpbox/packages/
[中] 看板应用侧：跳板机装 Grafana + Metabase；Grafana 两张
     （Ops / Production Overview），Metabase 三张业务
     （单件追溯 / 工单与型号 / 工站质量），按 db/dashboards/jumpbox/README.md
[已解决] 跑顺一段时间后，DROP 掉 9 张 legacy_* 表（2026-10-20 已执行；删前 CSV 快照在
     backups/legacy_before_drop_20261020/，随后 VACUUM (ANALYZE) 补齐全库统计信息）
[低] 约束/序列名 "1" 后缀清理
[低] 环检测：composition 目前只防了自引用，没防 A⊃B⊃A
[已解决] FT 工站应用已建（`apps/SkSB_FT`，2026-10-14/15）：Run（Connection / Product &
         Operator Info / 进度+步骤三个面板）+ Log 两页；每 5 秒自动补连并逐个测连、
         测试进行中暂停；结果写 `ft_result` + `ft_detail`。引擎从 BTS 移植裁剪。
         详见 `db/docs/PROJECT_NOTES.txt` §14。
[高] FT 站上线（原三件，前两件已完成）：
     1) ~~补 limits.csv~~ **已存在**：`test_step/limits.csv`，以及每个程序目录下的
        `pcba/902051/limits.csv`、`functional/902051/limits.csv`。
        （限值缺失时带命名限值的步骤一律 FAIL —— 刻意选的安全行为：宁可红，不可假过）
     2) ~~共享 env 装 PyVISA / EasyMCP2221~~ **已写进根 requirements.txt**
        （PyVISA==1.16.2、EasyMCP2221==1.8.4）
     3) 打包（build.bat ft）+ 现场按实物填 config.ini：**键名已变** —— 不再是
        `[test] steps_csv / limits_csv`，而是 `[test] model` + `[test] test_type`
        （pcba / functional），程序路径由这两者推导；认不出型号的仪器仍用 `[devices]` 钉死，
        单个程序的特殊设备写在它自己的 `devices.csv` 里
[已解决] 工站最小权限（2026-10-15 已执行）：db/sql/station_roles.sql 已在生产库跑过
         （自检查询 0 行），六个角色已建、口令已设（沿用 seakuda 那串）；仓库里六个
         config.ini 与其 .example 已指向各自角色。**剩现场部署**：各工站机器上的
         config.ini 要一并改（WD 段名是 [PostgreSQL]，其余 [database]；SkSB_Main 保持 seakuda）

================================================================================
9. 常见坑 / 经验（都踩过）
================================================================================
  - 贴 SQL 到 psql 时，别把 shell 命令（sudo ...）一起贴进去
  - `bs_result.voltage/resistance` 有 20 行是 **NULL**（历史遗留，没有逐电芯数据）——
    这行仍然表示"这颗电池过了 BS"（BS 无判定），**别删**（其中 4 行挂着 PC 结果）。
    库内注释已写明。数组本身能逐电芯查：`unnest(voltage) WITH ORDINALITY`
  - 按日统计别用 `<时间戳>::date`：会话时区不同会算出不同的"天"（应用是本地时区、
    看板/psql 是 UTC）→ 用生成列 `produced_on` / `welding_on` / `registered_on`
  - `schema.sql` 是 `pg_dump` 生成后处理出来的，**别手改**；改结构跑
    `db/sql/regenerate_schema.py`（它顺手去掉 `legacy_*` 和 psql 的 `\restrict`）
  - **Qt：槽函数里未捕获的 Python 异常会让 PyQt 直接 abort 进程**（退出码 0xC0000409，
    没有任何回溯）。BS 启动即崩就是这么来的：列名改了，而查旧列的那段恰好在槽里
    （`on_work_order_changed` → `get_work_order_product_id`）。查这种静默崩溃：
    把可疑步骤拆成脚本逐步 `print`，打印不出来的那一步就是它
  - 本机 `offscreen` / `minimal` 两个 Qt 平台插件是坏的（`QApplication` 构造即崩）；
    无头跑测试就用默认的 windows 插件（会闪一下窗口）
  - 改了列名/表名之后，**按 SQL 面扫一遍全应用**（`FROM/JOIN/INTO/UPDATE <旧名>`），
    别只测自己改过的那些函数 —— BS 那次崩溃就是这样漏过去的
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
从零重建一个库（实测过的五步；详见 db/sql/README.md）
  sudo -u postgres createdb production_db
  sudo -u postgres psql -d production_db -f db/sql/schema.sql            # 表结构（26 张 + 1 视图）
  sudo -u postgres psql -d production_db -f db/sql/seed_master_data.sql  # 主数据（型号/BOM/工单）
  sudo -u postgres psql -d production_db -f db/sql/station_roles.sql     # 六个工站的最小权限角色
  sudo -u postgres psql -d production_db -f db/sql/grant_app_privileges.sql  # SkSB_Main 的宽权限角色
  # 只跑 schema.sql 会得到"能连上但选不出工单"的空库；生产数据不在 seed 里，
  # 要留老数据就从 backups/*.dump 恢复，而不是重建。
================================================================================
