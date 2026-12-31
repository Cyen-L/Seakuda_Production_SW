# 推送台账

每次 `git push` 之后追加一条：时间、远程与分支、提交范围、这批提交的内容、以及工作区当时没被推上去的东西。
按时间倒序，最新在最上面。

---

## 2026-12-31 16:38 — origin/main `96bff2c..22c7eaa`（2 个提交）

| 提交 | 内容 |
|---|---|
| `22c7eaa` | FT 工程师版 `EngineerService.start_run()` 把当前加载程序的 `steps_csv` 写进运行 metadata 的 `TestStepFile`（调用方没传时自动补），修复工程师版跑 `VISUAL_CHECK`（及 `WAIT_UPS` GIF）时报 `needs the step table name to find its pictures`；`tests/test_engineer.py` 新增一条用例验证工程师版 `VISUAL_CHECK` 能从 step 表旁找到图片；`GET_INFO,TestStepFile` 在工程师版也随之有值 |
| `68a69fe` | （本轮之前已在本地提交、顺带推上去）`apps/SkSB_FT/test_step/functional|final_first|final_second/905021/test_step.csv` 加 LED 检查（`VISUAL_CHECK,animation,...`）、三段里加 FG/Stack 读段并给 final 表补差值计算 |

验证：FT `apps\SkSB_FT\tests` 下 `unittest discover` 290 tests OK（worktree）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`test_type = PCBA` / `model = 905051` 调试态）。`release\` 下的旧包仍是旧代码，需重打才带这些改动。

## 2026-12-30 17:43 — origin/main `c122861..24151ef`（1 个提交）

| 提交 | 内容 |
|---|---|
| `24151ef` | `version.txt` 成为版本、revision、changelog 的唯一载体：8 个 App 都加 `REVISION = 1`、升版本（BS 1.4.0 / HP 1.2.0 / PC 1.2.0 / Main 1.2.0 / WD 1.1.0 / BC 1.1.0 / FT 1.4.0 / BTS 1.2.0）并补英文 changelog；新增 `shared/app_version.py`（解析 VERSION/REVISION、`Name RevN` 标题、写发布版 version.txt）；`build.bat` 校验 REVISION 并把整份 version.txt（含完整 changelog + Built 日期）写进发布包，FT 用 `variants.csv` 该程序的 revision 盖 `REVISION`；BS/PC/HP/WD/FT 改为从 exe 旁 `version.txt` 读 revision（删掉 `config.ini [app] revision` 及 example），`register_revision.py` / `check_specs.py` 同步改读 version.txt（顺带修 `register_revision.py bc` 因 `release.family('bc')` 抛异常的旧问题）；所有窗口标题只显示 revision（`... Rev1`），FT engineer 同样，FT 主窗口去掉 `V1.0`；同步 README_CN/ENG、revision_policy、server_documentation、test_settings_proposal、各 App README 与 `SkSB_PC/train.ipynb`；新增 `apps/SkSB_FT/tests/test_app_version.py` |

验证：FT `unittest discover` 289 tests OK（worktree 与主检出各一遍）；BTS 回归 110 tests OK；BS/PC/HP/WD/BC/Main 各测试脚本全部 `ALL TESTS PASSED`；各 App 的 `revision()`/`window_title()` 实测返回 `1` / `... Rev1`；`register_revision.py hp/bc` 干跑分别读出 revision 1、app version 1.2.0 / 1.1.0；`shared/app_version.py` 用真实 FT `version.txt` 生成发布版含完整 changelog。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`test_type = PCBA` / `model = 905051` 调试态）、`User Manual/~$kSB_WD.docx`（未跟踪的 Word 锁文件）。`release\` 下的旧包仍是旧代码，需重打才带这些改动。

## 2026-12-30 14:02 — origin/main `88f149b..b471fac`（1 个提交）

| 提交 | 内容 |
|---|---|
| `b471fac` | `build.bat` 给 SkSB_FT 的 PyInstaller `EXTRA` 补上 USB relay 需要的参数（`--collect-all libusb --hidden-import pkg_about --hidden-import utlx --copy-metadata pkg_about --copy-metadata libusb --copy-metadata py-utlx`），修复打包后的 FT/Eng 发布包 `import libusb` 失败、`list_usb_relay_devices()` 返回空导致 New Connection 的 Serial 看不到 `SkdR1`/`SkdR2` |

验证：重打 `release\Seakuda Functional Test - Eng` 后，PYZ 中已有 `pkg_about`，`_internal\libusb\_platform\windows\x86_64\libusb-1.0.dll` 与 `libusb-1.0.30.post2.dist-info`、`pkg_about-2.5.0.dist-info`、`py_utlx-2.5.4.dist-info` 均已打入。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer` 调试态）、`User Manual/~$kSB_WD.docx`（未跟踪的 Word 锁文件）。

## 2026-12-30 11:53 — origin/main `e4ab56c..956d62e`（1 个提交）

| 提交 | 内容 |
|---|---|
| `956d62e` | FT 与 BTS 的 CAL_TEMP（0x08 BQ76952 路径）在测量前先把传感器温度偏移清零（写 `0x40=0`、`0x60` 按 0 和地址算校验和、`0x61=5`，等 0.5 秒），再读温度算 `temp_diff` 并按新值重算校验和写入；旧实现另存为 `apps/SkSB_FT/CAL_TEMP_BACKUP.py` 与 `apps/BTS/CAL_TEMP_BACKUP.py`；FT/BTS 各补一条验证零偏移先写的测试 |

验证：worktree 与主检出 FT `unittest discover` 285 tests OK、`test_cal_bps` 34 tests OK；BTS 回归 110 tests OK。

**没有推上去的（工作区里他本人的改动）**：`User Manual/~$kSB_WD.docx`（未跟踪的 Word 锁文件）。

## 2026-12-29 14:54 — origin/main `bd9dffd..5424a29`（2 个提交）

| 提交 | 内容 |
|---|---|
| `280a0fd` | SQL 注释英文化：`db/dashboards/metabase_queries.sql` 与 `db/sql/migrations/` 下 7 个迁移脚本中的中文注释翻成英文（仅注释，SQL 不变） |
| `5424a29` | Python 注释英文化与补说明：`SkSB_PC/detection.py` 剩余中文注释翻成英文；7 个 app + `shared/` + `db/` 共 199 个 `.py` 补齐模块/类/函数 docstring 与不易看懂逻辑的行内注释 |

验证：199 个 `.py` 文件剥离 docstring 后与 HEAD 做 AST 对比 `BEHAVIOUR_DIFF=0`（无任何可执行代码变化）；`python -m compileall apps shared db` 通过；全仓代码文件中文残留 0；BTS 109 条回归测试、BC/BS 离线逻辑测试通过。

**没有推上去的（工作区里他本人的改动）**：无（推送前后主检出工作区均干净）。

## 2026-12-29 14:11 — origin/main `b3d756e..78e0140`（1 个提交）

| 提交 | 内容 |
|---|---|
| `78e0140` | FT 905021 测试程序加 VISUAL_CHECK 步骤（三个 `test_step.csv`——functional / final_first / final_second——各加一行 `998,1,,VISUAL_CHECK,"animation,Please check LED after pressing Power Button",,,STOP,...`）及其素材：三份 `animation.gif`，以及 `functional/905021/` 下的 `LED0.png` / `LED1.png` / `LED3.png` / `Untitled-1.psd` / `animation.anicraft`（按用户选择的「全部素材一起推」一并入库） |

验证：11 个文件、+349 行，纯测试程序数据与素材，无代码改动，不涉及测试。

**没有推上去的（工作区里他本人的改动）**：无（推送后工作区干净）。

## 2026-12-29 14:06 — origin/main `e739e33..98cedfb`（1 个提交）

| 提交 | 内容 |
|---|---|
| `98cedfb` | `README_CN.md` / `README_ENG.md` 补两处缺口：导语与 §1 目录树加 `User Manual/`（8 本 `SkSB_*.docx`，注明 `SkSB_Main.docx` 即 Production DB Manager 手册）；§2 的 `SkSB_Main` 详细条目加 **Change Work Order** 与 **Delete Linked Unit** 两个 `+` 子条目（入口、`PROCESSING` 目标工单、拒绝条件、删除范围与二次确认、Log 事件） |

验证：只改两份 README 文本（+25 / −2 行），已核对 `User Manual/` 目录内实际 8 本 docx（BC / BS / FT / FT_Engineer / HP / Main / PC / WD）；无代码改动，不涉及测试。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/test_step/functional/905021/test_step.csv`、`final_first/905021/test_step.csv`、`final_second/905021/test_step.csv`，以及 `functional\905021\` 下未跟踪的 `animation.gif` / `animation.anicraft` / `LED0.png` / `LED1.png` / `LED3.png` / `Untitled-1.psd`。

## 2026-12-29 14:02 — origin/main `228fcea..6781b32`（4 个提交）

| 提交 | 内容 |
|---|---|
| `6781b32` | 两个 `version.txt` 补 changelog（SkSB_Main 1.1.0 加 2026-12-28 Change Work Order / 2026-12-29 Delete Linked Unit；SkSB_FT 1.3.1 加 VISUAL_CHECK GIF 与步骤问句），`apps/SkSB_HP/config.ini.example` 的 `product_length` 20→21 |
| `db3da95` | 第二轮手册评审 4 条修正：BS 封面 Date 改 24 December 2026（第 10 章 1.0 行保留 23 Dec）；FT §1.1 / §4.1 / §7.2 明确 `result\` 归档只属 Functional / Final release、PCBA 的 CSV 在 `data\pcba\<model>\`；HP §4.3 归档失败警告框措辞；FT Engineer §5.2 / §5.5 补 WAIT_UPS 的 GIF hint |
| `23a107b` | `SkSB_FT.docx` 与 `SkSB_FT_Engineer.docx` 升 Rev 1.1：VISUAL_CHECK 的 GIF 循环与步骤自带问句（代码 `e43af39`），Document Information 加 1.1 行，页脚 Rev 1.1 |
| `af9c24f` | `SkSB_Main.docx` 升 Rev 1.1（29 December 2026）：新增 §5.3 Change Work Order（图 6）与 §6.7 Delete Linked Unit（图 9 含 Warning 框），重拍 Work Order 页图（图 5 带 `Change WO...`），更新 §1.1 / §1.3 / §1.4 / §2.3 / §6.2 / §10.1 / §10.3，图号顺延为 13 图 |

验证：`check_pc_docx.py` 对 7 本手册 problems 0、`refs_check.py` 无缺失引用；Word COM 只读校验 SkSB_Main 26 页 / 14 表 / 13 图、FT 17 页 / 11 表 / 6 图、FT Engineer 17 页 / 8 表 / 7 图（三者均 Rev 1.1），BS 17 页 / 8 表 / 9 图（Rev 1.1），HP 17 页 / 12 表 / 6 图（Rev 1.0）。主检出的 `SkSB_BS.docx` 一度被 Word 占用，用户关闭窗口后才快进。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/test_step/functional/905021/test_step.csv`、`final_first/905021/test_step.csv`、`final_second/905021/test_step.csv`，以及 `functional\905021\` 下未跟踪的 `animation.gif` / `animation.anicraft` / `LED0.png` / `LED1.png` / `LED3.png` / `Untitled-1.psd`。

## 2026-12-29 11:24 — origin/main `72edd95..55789ec`（1 个提交）

| 提交 | 内容 |
|---|---|
| `55789ec` | DB Manager 新增 **Delete Linked Unit**：Tables→item 右键入口 + `delete_linked_unit.py` 弹窗（只读预览要解除的 A/B/C、将删的 composition 历史行与各站测试条数，Operator 必填、二次确认不可恢复）；`database.preview_delete_linked_unit` / `delete_linked_unit` 单事务物理删除整机 Z（`item`、`parent=Z` 的 `composition`、Z 名下的 FT/HP/BI/BS/PC/WD 结果），保留 A/B/C 的 item 与测试；非 product、无 live component、已装在别的整机、无工单或工单 COMPLETED/CANCELLED 一律拒绝；新增 `test_delete_linked_unit.py` 与对话框用例；README_CN/ENG 同步 |

验证：worktree 与主检出 `test_delete_linked_unit.py`、`test_tab_behaviour.py` 及 SkSB_Main 其余测试脚本全部 `ALL TESTS PASSED`；生产库只读预览校验未跑成（当前连 `192.168.100.2:5432` 超时）。SkSB_Main 从源码运行，需重启进程才出现新菜单。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/test_step/functional/905021/test_step.csv`、`final_first/905021/test_step.csv`、`final_second/905021/test_step.csv`，`functional\905021\` 下未跟踪的 `animation.gif` / `animation.anicraft` / `LED0.png` / `LED1.png` / `LED3.png` / `Untitled-1.psd`，以及 `User Manual/~$kSB_BS.docx`。

## 2026-12-28 16:25 — origin/main `272eaf0..17f0a77`（2 个提交）

| 提交 | 内容 |
|---|---|
| `63c5e9f` | DB Manager 新增正式 **Change Work Order**：Work Order 页 `Change WO...` 按钮与 Tables→Item 右键入口；对话框 `change_work_order.py`（只列 `PROCESSING` 工单、Operator、只读预览）；`database.change_work_order` 单事务把成品与在装非 part 后代（电池/子装配）一起改工单，parts 与已拆件不动，已装组件单改被拒，成品校验目标工单型号，写 Log；新增 `test_work_order_change.py` 与对话框测试；README_CN/ENG 同步 |
| `17f0a77` | 修复 Change Work Order 的 `column "kind" does not exist`：锁定目标行 SQL 改为 join `model` 取 `m.kind`（`FOR UPDATE OF i`） |

验证：DB Manager 全部 11 个测试脚本 `ALL TESTS PASSED`；对生产库只读校验 `preview_work_order_change(905021021112610000301)`（2 个联动目标、3 个 part）、修复后的锁行查询与 `fetch_processing_work_orders()` 均通过，未写入数据。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/test_step/functional/905021/test_step.csv`、`final_first/905021/test_step.csv`、`final_second/905021/test_step.csv`，以及 `functional\905021\` 下未跟踪的 `animation.gif` / `animation.anicraft` / `LED0.png` / `LED1.png` / `LED3.png` / `Untitled-1.psd`。

## 2026-12-28 11:41 — origin/main `fb8817e..e43af39`（2 个提交）

| 提交 | 内容 |
|---|---|
| `e43af39` | FT `VISUAL_CHECK` 支持 GIF 与询问文字：`_VisualCheckDialog` 对 `.gif` 用 `QMovie` 循环播放（先读第一帧再 `setScaledSize`，播完自动重播，关闭即停），Command 逗号后可带询问文字替换固定的 `Please check the device.`；`VISUAL_CHECK_SUFFIXES` 加 `.gif`；README 补写法；`test_engine.py` / `test_prompts_ui.py` 新增 5 条用例 |
| `e8382e4` | （12-24 本地已有、这次顺带推上去）FT `READ_UPS` 报错区分端口无响应 / 回的是文本 / 固件版本不明 |

验证：主检出 `apps\SkSB_FT\tests` 全量 `unittest discover` 284 个通过（worktree 提交 `62d300b`，主检出 cherry-pick 为 `e43af39`）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/test_step/functional/905021/test_step.csv`、`final_first/905021/test_step.csv`、`final_second/905021/test_step.csv`，以及 `functional\905021\` 下未跟踪的 `animation.gif` / `animation.anicraft` / `LED0.png` / `LED1.png` / `LED3.png` / `Untitled-1.psd`。

## 2026-12-24 11:23 — origin/main `7e99508..90ed173`（4 个提交）

| 提交 | 内容 |
|---|---|
| `90ed173` | 为 WD / BC / FT / HP / DB Manager 手册补 9 张新截图并同步重排图号：BC 图 4 已装配提示、图 5 扫错组件拒绝（6 图）；FT 图 3 `Test step - confirm`、图 4 `Test step - input`（6 图，原 PCBA / Log 顺延为 5 / 6）；WD 图 5 `Product not resolved`、图 6 `Duplicate serial numbers`（7 图，Log→7）；HP 图 5 失败示例（6 图，Log→6）；DB Manager 图 7 `Insert Row` 对话框、图 9 Tools 页（11 图，Replace→8、Export Result→10、Log→11）；BC / FT / WD 封面与 Document Information 日期改为 24 December 2026 |
| `8ff01f1` | 按评审清单修改 4 本手册：BS 升手册 Rev 1.1（封面 / 页脚 / §10 新增 1.1 行），正文 `AT526B Battery Tester V1.1`→`V1.3`，新增 §4.3 Local archive（`result/<serial>-<yyMMddHHmmss>.csv` + `result/summary.csv`、Archive Failed / `Test result archive failed`），§1 / §4 补归档说明，原 §4.3–4.5 顺延为 4.4–4.6，9 张截图裁掉旧 V1.1 标题栏；DB Manager §6.6 交叉引用 9.3→9.4、`Serial::`→`Serial`、§9.2 链式筛选措辞；BC `[labels]` 说明改为 4100xx 板显示 PCBA，并改回直引号；FT 封面注 application version 1.3.1、§2.3 补 bench 模式连接提示 |
| `31124de` | 新增 `User Manual/SkSB_Main.docx`（Production DB Manager V1.1 手册，当时 22 页 / 11 章 / 13 表 / 9 图：Create / Trace / Work Order / Tables / Tools / Log 六页签、行表单 / 过滤 / 搜索 / 导出、Replace Component、FT 导入、结果导出） |
| `80ee101` | 新增 `User Manual/SkSB_HP.docx`（Seakuda HiPot Station V1.1 操作员手册，当时 16 页 / 8 章 / 12 表 / 5 图：等待测试仪、就绪、Change the setup、PASS、Log） |

验证：`check_pc_docx.py` 对最终五本改图手册均 `problems 0`（图号 1..N、图片 rels 完整、样式 / 编号可解析）；Word 只读校验 BC 15 页 / 290 段 / 9 表 / 6 图、FT 17 页 / 357 段 / 11 表 / 6 图、WD 17 页 / 352 段 / 9 表 / 7 图、HP 17 页 / 342 段 / 12 表 / 6 图、DB Manager 23 页 / 440 段 / 13 表 / 11 图，BS 17 页 / 239 段 / 8 表 / 9 图（Rev 1.1），页脚修订号分别为 BS Rev 1.1、其余 Rev 1.0；章节交叉引用全部可解析；无残留 WINWORD.exe。

**没有推上去的（工作区里他本人的改动）**：无（推送后工作区干净）。

## 2026-12-24 09:53 — origin/main `33785fa..ea0da4b`（1 个提交）

| 提交 | 内容 |
|---|---|
| `ea0da4b` | 为 SkSB_BS 与 SkSB_PC 增加本地 `result/` 归档：BS 每次测试一个 `bs_result` 同列 CSV（per-cell 用 `\|` 拼一格）并追加一行到 `result/summary.csv`（含 PASS/FAIL 与标量统计），在线/离线都写、失败只报 Archive Failed 不挡入库；PC 每次 PASS 存整帧 raw + marked 两张 JPEG（文件名含串号、operator id、时间）并新增 `archive.py`；两站升号（BS 1.3.0 / PC 1.1.0，标题与 README 同步 V1.3 / V1.1）、README 补归档说明、`.gitignore` 忽略两个 `result/`；新增 `test_archive.py` 并扩充 `test_offline_store.py` |

验证：BS `test_offline_store.py` / `test_session.py` / `test_test_session.py` 与 PC `test_archive.py` / `test_cell_tracker.py` / `test_detection_config.py` / `test_detector.py` 均 `ALL TESTS PASSED`，另做 PC `_save_pass` 归档与入库串联检查通过。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`、`apps/SkSB_FT/test_step/functional/902051/limits.csv`。

## 2026-12-23 17:10 — origin/main `b78dda1..1c479c3`（5 个提交）

| 提交 | 内容 |
|---|---|
| `1c479c3` | 8 个 app 的 `apps/<App>/version.txt` changelog 全部改成英文（表头 `Changelog (newest on top)`，覆盖 BTS / SkSB_BC / SkSB_BS / SkSB_FT / SkSB_HP / SkSB_Main / SkSB_PC / SkSB_WD），`VERSION` 行未变 |
| `8e466b9` | 按 11-06 之后的提交补 changelog 并升号：SkSB_BS 1.1.0 → 1.2.0（含窗口标题、启动日志、README 改 V1.2）、SkSB_HP 1.0.0 → 1.1.0（含窗口标题、README 改 V1.1）、SkSB_Main 1.0.0 → 1.1.0；PC / WD / BC 保持 1.0.0 |
| `370649e` | DB Manager Tools 页导出 BS、WD、PC、FT、HP 结果（`Export Result...` 支持五个工站勾选、按工单/型号/test type 逐级筛选） |
| `7deb5f5` | DB Manager 加筛选、跨页搜索、导出、状态操作与行详情 |
| `3cf3148` | DB Manager 加 Tools 页、页内筛选、带类型的行表单与 CSV 导出 |

验证：BS 的 `test_offline_store.py` / `test_test_session.py` 与 HP 的 `test_config.py` / `test_hipot.py` / `test_offline_store.py` / `test_tester.py` 均 `ALL TESTS PASSED`；其余改动只动 `version.txt` 文本与标题字符串，未改逻辑。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`、`apps/SkSB_FT/test_step/functional/902051/limits.csv`。

## 2026-12-23 16:01 — origin/main `eff989e..05dedc8`（7 个提交）

| 提交 | 内容 |
|---|---|
| `05dedc8` | `apps/SkSB_Main/test_ft_export_dialog.py` 日期范围用例改成相对今天（`QDate.currentDate().addDays(1)`），不再随日历日期腐化 |
| `0df50dc` | DB Manager 8 条优化全部落地：`DataTab` 表结构元数据缓存（`on_refresh_clicked` 才重读）、Log 页批量加载与单 logger、Work Order 勾选只 `setColumnHidden`、`database.py` 共享会话 `_ReusedConnection`（`close()` 只结束事务、`SELECT 1` 探活、`close_connection()` 在关窗调用）与 BOM 型号缓存、静默刷新保留当前页、`QSettings` 记窗口几何与上次 Tab、填表关重绘、Trace / Work Order 延后到首次切页加载；新增 `test_tab_behaviour.py` |
| `89d3daa` | DB Manager 原始表从「每表一个 Tab」收成固定 5 个 Tab（Create / Trace / Work Order / Tables / Log），新增 `tab_tables.py`：下拉选表、组标题禁用、记住上次（`QSettings`）、`DataTab` 选中才创建；README_CN / README_ENG 目录说明补 Tables 页；新增 `test_tab_tables.py` |
| `e4bff3b` | 新增 `User Manual/SkSB_FT.docx`（FT 操作员手册） |
| `defe8a2` | 新增 `User Manual/SkSB_BC.docx`（BC 操作员手册） |
| `8bd8a8b` | 新增 `User Manual/SkSB_FT_Engineer.docx`（FT 工程师手册） |
| `43ef379` | 新增 `User Manual/SkSB_WD.docx`（WD 操作员手册） |

验证：DB Manager 全部 10 个脚本（test_tab_data / test_trace / test_wizards / test_pcba_import / test_replace_component / test_ft_export / test_ft_export_dialog / test_tab_work_order / test_tab_tables / test_tab_behaviour）均 `ALL TESTS PASSED`；对生产库只读实测连接复用（`SELECT 1` 回 IDLE、第二次取到同一会话、`get_user_tables()` / `fetch_work_orders()` 正常）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`、`apps/SkSB_FT/test_step/functional/902051/limits.csv`。

## 2026-12-23 14:08 — origin/main `7883012..ab6473b`（5 个提交）

| 提交 | 内容 |
|---|---|
| `ab6473b` | 按 `SkSB_BS.docx` 的版式整份重做 `User Manual/SkSB_PC.docx`（9 章 / 8 表 / 10 图 / 20 页）：界面描述按草稿的 10 张截图写（CHECKING / PASS 角标、错极性红圈加电芯名、缺电芯黄色 ?、`Expected N packs, detected M`），流程、11 项开机校验、强制放行、离线队列、Log 与 28 行排障表按 SkSB_PC 代码补全，页脚与文档标题改为 SkSB-PC；原草稿未删，备份留在 `.qwen\tmp\SkSB_PC.before-rebuild.docx` |
| `e5517c9` | 收尾 BS 手册其余校正（§7 表头大小写、Stop 与连接丢失提示、DISCONNECTED 状态、变异性失败提示等） |
| `24e75a3` | 对照 V1.1 站修正 `SkSB_BS.docx` 其余条目 |
| `c53ade7` | `apps/SkSB_BS/README.txt` 与新 V1.1 站对齐（版本号、tab_history 列注释、Record 页字段与状态文字、离线文件说明） |
| `507c340` | SkSB_BS 启动日志改记 V1.1 |

验证：Word 只读打开 `SkSB_PC.docx` 20 页 / 344 段 / 8 表 / 10 图，包结构检查 0 错；`SkSB_BS.docx` 17 页 / 8 表；BS 的 `test_test_session.py` / `test_offline_store.py` 两轮均 `ALL TESTS PASSED`。纯文档与一条日志字符串改动，未涉及 SkSB_PC 代码。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`、`apps/SkSB_FT/test_step/functional/902051/limits.csv`。

## 2026-12-23 11:31 — origin/main `1d6c6e2..763f033`（1 个提交）

| 提交 | 内容 |
|---|---|
| `763f033` | 新增操作员手册目录 `User Manual/`：`SkSB_BS.docx`（重做后的 SkSB-BS 操作员手册，AT526B Battery Tester V1.1，含 9 张编号标注截图，已修步骤编号连续、图片位置、连接失败提示、员工下拉默认值、工单电池过滤、序列号真实报错文案与排错表）与 `SkSB_PC.docx`（SkSB-PC 操作员手册草稿） |

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`、`apps/SkSB_FT/test_step/functional/902051/limits.csv`。

## 2026-12-21 16:25 — origin/main `97210ae..0da57ba`（3 个提交）

| 提交 | 内容 |
|---|---|
| `fae979f` | 工程师包回到 SkSB_FT 自己的 PyQt5 engineer build：`build.bat eng` / `ft-eng` → `Seakuda Functional Test - Eng`（入口 `main_eng.py`），7 页沿用 BTS 按钮输入、共用 FT 引擎与全部程序、不连库，结果落 `result\` 并追加 `result\history.csv`；runner 增加 Debug Mode From Step（`pause_from_step`）与 Next / Stop / Exit Debug Mode；BTS 恢复独立工具 `build.bat bts`（Battery Testing Software），删除 `db/ops/sync_ft_programs.py` |
| `3e3aa52` | FT 操作员站断库也能开始测试：`database.py` 缓存员工与成品 item 到 `data\employee.csv` / `data\item.csv`（启动与每 5 分钟刷新），数据库不可达时从缓存解析员工与扫描序列号，结果走原有离线队列；无缓存/缓存没有该序列号时给出明确提示；设置台账检查改后台，启动不再卡 5 秒 |
| `0da57ba` | 缓存文件读写加 `_CACHE_LOCK`，避免并发刷新与员工列表写入打架 |

验证：主检出 `unittest` 280 tests OK（含新增 `test_database_cache` 7 条）；`fae979f` 另在 worktree 试构建 `build.bat eng` 成功。exe 未重打：要 `build.bat ft ...` / `build.bat eng` 后新逻辑才进发布包。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`、`apps/SkSB_FT/test_step/functional/902051/limits.csv`。

## 2026-12-18 16:38 — origin/main `1bb800b..2cfa796`（2 个提交）

把 12/10 留在本地 `ft-eng-bts` 分支上没合并的「工程师包换回 BTS」搬上当前 main，补了 main 之后新增的 Final_First / Final_Second 与 result 归档的冲突：

| 提交 | 内容 |
|---|---|
| `52ea4fe` | FT 去掉 engineer 模式：删除 `role` 字段、Program / Manual 两页，`variants.csv` 去掉 role 列（保留全部 Operator 行含 Final_First / Final_Second）；`config.ini [eng]` 改为 `[bench]`，仅保留 `connection_check`（false = 台架调试：不拦设备、操作员记 BENCH、序列号免验、整站不连库、结果落 `result\`）；build.bat 的 `eng`（兼容 `ft-eng`）构建 `Seakuda BTS - Eng` 并在构建时调用 `db/ops/sync_ft_programs.py` 同步 FT 程序为 BTS profile；`shared/release.py` 指纹去掉 role；同步 README_CN / README_ENG / production_flow / revision_policy |
| `2cfa796` | BTS 增加 FT 已有的动作：`MCP_READ_DSP`、`HEX2BYTE`、`DSP_WRITE_SERIAL`、`DSP_READ_SERIAL` 与 WRITE 原始字节路径，新增 `app/services/dsp_sn.py`；`sync_ft_programs.py` 读非 UTF-8 的旧表时使用 `errors='replace'` |

验证：worktree 与主检出 `SkSB_FT\tests` 下 `python -m unittest` 均 261 tests OK，`test_offline.py` / `test_manager.py` 均 `ALL TESTS PASSED`；BTS 回归 109 tests OK；worktree 临时移除 pause 试构建 `build.bat ft Functional 905021` 与 `build.bat eng` 均成功，`eng` 同步 10 个程序、跳过 `functional-901155`（缺 SERIAL_QUERY / VISUAL_CHECK）与 `functional-902051`（缺 BUTTON_CHECK / LCD_QUERY_CAL / VISUAL_CHECK / WAIT_DEVICE）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/test_step/functional/902051/limits.csv`。本地分支 `ft-eng-bts` 仍保留（其两个原提交已整合进上面的提交）。

## 2026-12-17 21:41 — origin/main `566e925..e835ab3`（2 个提交）

| 提交 | 内容 |
|---|---|
| `e835ab3` | `SkSB_FT` 的 LCD_DATA 读帧也支持新固件那种没有 `VAC_RMS=` / `TIME_DISPLAY=` 起止标记的流：按重复出现的字段名切帧，旧带标记的帧仍走原路径；超时错误里附 `fields seen` 字段列表 |
| `d1922de` | LCD_QUERY / LCD_QUERY_CAL 不再要求 `\r\n`、固定 34 行和 `TIME_DISPLAY=<数字>`：按 `VAC_RMS=` 到 `TIME_DISPLAY=` 标记读帧，兼容 CRLF/LF/CR、字段增减与非数字时间显示；同步 README 与测试 |

验证：worktree `unittest discover` 259 tests OK。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（调试态）、`apps/SkSB_FT/variants.csv`、`apps/SkSB_HP/config.ini`、`functional/901050/{test_step,limits}.csv`、`functional/902051/test_step.csv`（第 12 步改成了 `USB-PD_Pmeas`）、`functional/905021/{test_step,limits}.csv`、未跟踪的 `'2026-12-11'`、`24510`、`apps/SkSB_FT/result/`、`test_step/final_first/`、`test_step/final_second/`、`functional/901050/` 下的 png/psd/anicraft/gif。

## 2026-12-16 15:39 — origin/main `be80bff..f45ce10`（1 个提交）

| 提交 | 内容 |
|---|---|
| `f45ce10` | `SkSB_FT` 的 `WAIT_UPS` 支持可选第三段 GIF 名：Command 写成 `field,timeout_sec[,gif_name]`，轮询期间弹出不可手动关闭的非模态 GIF 提示框（`_GifHintDialog` 用 `QMovie` 循环播放、按屏幕 60% 缩放，PASS / 超时 / Stop 时由 runner 收起）；GIF 放在 step 表旁、与 VISUAL_CHECK 同规则查找（只认 `.gif`），缺失则步骤在弹窗前直接 FAIL。改动在 `runner.py`、`ui/prompts.py`、`tests/test_engine.py`、`tests/test_prompts_ui.py`、`README.txt` |

验证：主检出 `apps\SkSB_FT\tests` 下 `env\Scripts\python.exe -m unittest` 254 tests OK。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_HP/config.ini`、`apps/SkSB_FT/variant.ini`（调试态）、`apps/SkSB_FT/variants.csv`、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `'2026-12-11'`、`apps/SkSB_FT/result/`、`test_step/final_first/`、`test_step/final_second/`、`functional/901050/` 下的 `Unplug - *.png` / `Untitled-1.psd` / `plug_in.anicraft` / `plug_in.gif` / `unplug.gif`。

## 2026-12-16 11:13 — origin/main `9a91dc3..4e21df5`（2 个提交）

| 提交 | 内容 |
|---|---|
| `4e21df5` | `SkSB_FT` 修复上一台机器的序列号被下一次运行复用：`ui/run_tab.py` 的 `on_run_finished()` 清空已解析的 `_unit`、Product ID / Work Order 标签与序列号输入框；`on_start()` 优先取输入框里的序列号重新解析，框里有值就不再用之前解析过的 unit。`tests/test_run_tab_offline.py` 补 2 条回归测试 |
| `65ca8c2` | 之前留在本地未推的提交：新增访问与账号交接附录 |

验证：主检出 `unittest discover` 248 tests OK，`test_manager.py` / `test_offline.py` 均 `ALL TESTS PASSED`。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_HP/config.ini`、`apps/SkSB_FT/variant.ini`（调试态）、`apps/SkSB_FT/variants.csv`、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `'2026-12-11'`、`apps/SkSB_FT/result/`、`test_step/final_first/` 与 `test_step/final_second/`。

## 2026-12-15 17:02 — origin/main `d314b52..eeb7820`（3 个提交）

| 提交 | 内容 |
|---|---|
| `eeb7820` | `apps/SkSB_FT/variants.csv` 补上 `Final_First 901050` 一行（`Seakuda Functional Test - Final_First - 901050 - Rev1,operator,Final_First,901050,1`），此前 `build.bat ft final_first 901050` 报 `no row in apps\SkSB_FT\variants.csv for final_first 901050` |
| `faa303b` | 之前留在本地未推的提交：新增七章服务器文档 `db/docs/server_documentation.md` |
| `faa41f4` | 之前留在本地未推的提交：新增英文 `README_ENG.md`，原 `README.md` 改名为 `README_CN.md` |

验证：`loader.load_steps` 实读主检出 `test_step/final_first/901050/test_step.csv` 得 244 个 step（含 `Temp` 列与 999 号 `INPUT, =={ProductSerial}`）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_HP/config.ini`、`apps/SkSB_FT/variant.ini`（调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `'2026-12-11'`、`apps/SkSB_FT/result/` 与 `test_step/final_first/`。

## 2026-12-15 15:30 — origin/main `d2094d9..ffb53eb`（2 个提交）

| 提交 | 内容 |
|---|---|
| `ffb53eb` | `SkSB_BS` 的 Connection 页每秒刷新 Port 下拉框：`ConnectionTab` 新增 `PORT_REFRESH_MS = 1000` 与 `port_refresh_timer`，`showEvent` 启动、`hideEvent` 停止（仅在本页可见时刷新）；`update_ports()` 在下拉展开时跳过、端口列表未变时不重建，重建时保留当前选中或手动输入的端口 |
| `1002185` | 之前留在本地未推的一个提交：`SkSB_HP` 每次 HiPot 测试通过都额外在本机归档一份结果（`offline_store.py` / `paths.py` / `tab_run.py` / README 及 `test_offline_store.py`） |

验证：BS 的 `ConnectionTab` 用 offscreen Qt 验证（定时器 1000ms、显隐启停、列表变化后更新并保留选中项）通过。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_HP/config.ini`、`apps/SkSB_FT/variant.ini`（调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `'2026-12-11'`、`apps/SkSB_FT/result/` 与 `test_step/final_first/`。

## 2026-12-15 11:00 — origin/main `af7974c..8eca1db`（3 个提交）

| 提交 | 内容 |
|---|---|
| `fe5270d` | `SkSB_HP` 的 Serial Number 位数设置移到 `config.ini` 的 `[serial]` 段：`model_prefix_length` / `part_length` / `battery_length` / `product_length`（0 或不写沿用 `shared/serials.py` 的共用默认 6/16/14/20）；`config.py` 新增 `serial_settings()`，`offline_store.serial_rules()` 改为 `serials.line_rules(serial_settings())`，与 BC/BS 的 `from_settings()` 合并机制一致；`config.ini`、`config.ini.example`、`README.txt` 同步，`test_config.py` 补 2 条、`test_offline_store.py` 补 1 条 |
| `8eca1db` | 修正 `SkSB_HP/config.py` 的 `_read_config()` docstring：序列规则默认值在 `shared/serials.py`，`[serial]` 只做本站固定，不再写旧的数据库 `serial_rule` 表 |
| `3160e77` | 之前留在本地未推的一个提交：`SkSB_FT` 把操作员 FT 的运行归档到 `result/`，离线结果注明未上传（`offline.py` / `station.py` 及对应测试） |

验证：主检出 HP 四个测试脚本 `test_config.py` / `test_offline_store.py` / `test_hipot.py` / `test_tester.py` 全部 `ALL TESTS PASSED`；`offline_store.OfflineStore({}).serial_rules()` 实读主检出 config 得到 `(6, {'part': 16, 'battery': 14, 'product': 20})`。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_HP/config.ini`（他把 `product_length` 改成 21）、`apps/SkSB_FT/variant.ini`（调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final_first/`。

## 2026-12-15 10:21 — origin/main `8207043..29a8b6e`（1 个提交）

| 提交 | 内容 |
|---|---|
| `29a8b6e` | `SkSB_FT` 彻底去掉 `ft_result.program`：`database.save_run()` 回到 6 列 INSERT（不再带 `program`），`station._save_run()` / `_queue_unwritten_run()` 不再传它，离线队列 `RESULT_HEADER` / `queue_run()` / `_record_run()` / `_upload()` 同步去掉（老队列文件里多出的 `program` 列按列名读会被忽略）；删掉从未执行的 `db/sql/migrations/ft_result_program_migration.sql`；`db/sql/preflight_checks.sql` 第 8 条 FT 台账 station 改为由 `lower(test_type)` + `item.model_id` 推导（`produced_on < 2026-12-09` 的老行仍算 `'ft'`）；`db/sql/import_tbi_ft.py` 去掉探测 `program` 列的分支与提示；`README.md`、`db/docs/production_flow.md`、`db/docs/revision_policy.md` 文档同步。台账自检 `station_code()` / `check_settings_ledger()` 保留（按 variant 的 `ft-<test_type>-<model>` 对台账，与结果列无关） |

验证：主检出 `unittest discover` 243 tests OK，`test_offline.py` / `test_manager.py` 均 `ALL TESTS PASSED`；生产库上 `EXPLAIN INSERT INTO ft_result (employee_id, item_id, test_type, produced_time, pass, revision_ver) ...` 通过、预检 #8 推导 SQL 可执行（老行落到 `ft`）。生产库未改任何结构，不需要迁移；`release\` 下现有 V1.1.0 包仍含旧代码，需用当前代码重打 Operator 包。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final_first/`。

## 2026-12-15 09:27 — origin/main `5ddcd44..d2269c7`（1 个提交）

| 提交 | 内容 |
|---|---|
| `d2269c7` | `SkSB_Main` 的 Trace 树把 FT 的 `test_type` 显示出来：`database.fetch_ft_results()` 多查 `ft_result.test_type`，`trace._ft_results()` 把节点 Type 写成 `FT - Functional` / `FT - Final_First` / `FT - Final_Second`（空 test_type 仍显示 `FT`），`station` 仍为 `FT` 所以还能展开步骤；`test_trace.py` 补对应断言 |

验证：worktree 与主检出 `test_trace.py` 均 `ALL TESTS PASSED`；用生产库模拟展开序列号 `905021031112612000101` 得到 14 条 FT，最后一条显示 `FT - Final_First` / `PASS (2026-12-12 12:22 by Local)`。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer`、`test_type = functional`、`model = 901050` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/`、`test_step/final_first/` 与 `'2026-12-10`。

## 2026-12-15 09:20 — origin/main `0da2ab6..68636ae`（2 个提交）

| 提交 | 内容 |
|---|---|
| `32ab5e5` | `SkSB_FT` 的 Test Type 扩为四种：`PCBA`、`Functional`、`Final_First`、`Final_Second`。`config.TEST_TYPES`、报错/文档与 `variants.csv`（新增 905021 的 Final_First / Final_Second 两行 Rev1）同步；`test_step\final\905021` 改名为 `test_step\final_first\905021`；只有 PCBA 仍走整站离线，Final_* 与 Functional 一样连库写 `ft_result`，程序身份 `final_first-<model>` / `final_second-<model>` |
| `68636ae` | 新增 `db/sql/import_tbi_ft.py`：把 `temp/TBI/<product>/<stage>/<serial>-<time>.csv` 可重复导入 `ft_result` + `ft_detail`（BATTERY→905021、BUB→905051；FUNCTIONAL→Functional、FINAL TEST- 1st→Final_First、FINAL TEST- 2nd→Final_Second），已存在的 `(item_id, produced_time)` 跳过；`db/sql/README.md` 登记用法 |

验证：worktree 与主检出 `unittest discover` 均 243 tests OK，`test_manager.py` / `test_offline.py` 均 `ALL TESTS PASSED`。TBI 29 个 CSV 已用新脚本导入生产库：`ft_result` +29（Final_First 11、Functional 18；905021 24 / 905051 5，全部 PASS），`ft_detail` +1993，`ft_result` 合计 689；重跑 `--dry-run` 显示 skipped 29。生产库 `ft_result` 目前仍无 `program` 列，导入行未写该列。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer`、`test_type = functional`、`model = 901050` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/`、`test_step/final_first/` 与 `'2026-12-10`。

## 2026-12-10 16:37 — origin/main `1461402..dba7fd9`（1 个提交）

| 提交 | 内容 |
|---|---|
| `dba7fd9` | FT-Eng（以及任何 `connection_check = false` 的台架）每次运行单独一个结果 CSV：`result\<serial>-<yyMMddHHmmss>.csv`（如 `4100229999990010-261210153025.csv`），列沿用 ft_detail 的每行布局（Step/Timestamp/Device/…），序列号与时间只在文件名里；不再追加 `result\ft_result.csv` + `ft_detail.csv`。同一秒同一序列号保留两份（第二份 `_2`）。`offline.local_run` 换签名，`station._save_local_run` 跟着改并在 Log 页记路径；`paths.py`、`apps/SkSB_FT/README.txt`、`db/docs/production_flow.md`（原写着 `data\eng\`）同步 |

验证：worktree 与主检出 `test_offline.py` 均 `ALL TESTS PASSED`，`test_manager.py` `ALL TESTS PASSED`，`unittest discover` 242 tests OK。exe 未重打（要 `build.bat ft-eng` 才生效）；主检出 `result\` 里旧的 `ft_result.csv` / `ft_detail.csv` 没删。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final/`。

## 2026-12-10 16:17 — origin/main `0642049..ab7776a`（1 个提交）

| 提交 | 内容 |
|---|---|
| `ab7776a` | `apps/SkSB_FT/README.txt` 补两处：`devices.csv` 的 Address 支持 `<vid>:<pid>@<serial>`（901050 两台 GPM-8213 的写法与「序列号对不上就亮红」）；READ_UPS 取帧时序（清缓冲 → 0.25 s → 再清 → 0.5 s → 读，窗口取最新帧）与约 1.8 s/步、WAIT_UPS 每轮 poll 同样付费 |

验证：纯文档改动，未跑测试（前一条提交的代码测试为 242 tests OK）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final/`。

## 2026-12-10 15:59 — origin/main `0899101..f5bd2f6`（1 个提交）

| 提交 | 内容 |
|---|---|
| `f5bd2f6` | READ_UPS 仍读回旧帧：改为 清缓冲 → 等 0.25 s（让适配器已 latched 的那帧落进驱动）→ 再清一次把它丢掉 → 等 0.5 s → 再读；每次读取按一帧（112 B）取，帧已在缓冲里时不再空等一个超时。`WAIT_UPS` 共用同一函数 |

验证：worktree 与主检出 `test_manager.py` 均 `ALL TESTS PASSED`，`unittest discover` 242 tests OK。真机未验：主检出的调试会话（`apps\SkSB_FT\main.py`，PID 28348/26028）仍占着 COM21，打开报 `Access is denied`。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final/`。

## 2026-12-10 15:35 — origin/main `31edc9c..f9277ac`（2 个提交）

| 提交 | 内容 |
|---|---|
| `f9277ac` | 901050 的 `devices.csv`：PWA1=`2184:0052@GEZ873356`、PWA2=`2184:0052@GEZ873374`，改按 VID:PID + USB 描述符序列号绑定，不再依赖会变的 COM 号 |
| `0c4d878` | `devices.csv` 的 Address 支持 `<vid>:<pid>@<serial>`（`usb_ids.split_serial`；端口序列号大小写与首尾空格不敏感）；`@` 前不是 id 对时加载即拒绝 |

验证：真实端口表现算 PWA1→COM19、PWA2→COM20，序列号写错→`None`（该行亮红、不顶替成另一台）；worktree 与主检出 `test_manager.py` 均 `ALL TESTS PASSED`，`unittest discover` 242 tests OK。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final/`。

## 2026-12-10 14:53 — origin/main `443bd24..d644824`（1 个提交）

| 提交 | 内容 |
|---|---|
| `d644824` | READ_UPS：进入读取前先清一次串口输入缓冲，并返回窗口里**最新**的一整帧（原来正向扫描，返回的是最旧那帧）；跨两次 `read()` 的半帧保留续读，不再每次 `reset` 倒掉重来 |

验证：worktree 与主检出 `test_manager.py` 均 `ALL TESTS PASSED`，`unittest discover` 239 tests OK。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/variant.ini`（`role = engineer` 调试态）、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `apps/SkSB_FT/result/` 与 `test_step/final/`。

## 2026-12-10 11:29 — origin/main `adfe7d6..24374f4`（9 个提交）

FT 901050 台架从「连不上」到「能跑完整套」的一轮，全部在 `apps/SkSB_FT`：

| 提交 | 内容 |
|---|---|
| `24374f4` | 不写库的结果改落 `apps/SkSB_FT/result/`：engineer 版，或任何版本 `[eng] connection_check = false`（原先是 `data/eng/`，且该开关只对 engineer 生效） |
| `1080bf4` | README 新增 "Reading the UPS packet"：READ_UPS / WAIT_UPS 的全部字段、换算与帧校验 |
| `cc2efed` | READ_UPS/WAIT_UPS 的字段名大小写与首尾空格不敏感（`ups_` 前缀仍是名字的一部分） |
| `d3ccbe9` | 901050 功率表绑定：PWA1=COM19、PWA2=COM20 |
| `ef51352` | 两台电子负载各钉一个 token（ELD1=IT8615、ELD2=IT8701），带编号的 token 不再回落到同类第一台 |
| `1694a54` | 不再给功率表发 `*IDN?`（GPM-8213 的答复要等下一次写入才发出，会把型号串混进测量读） |
| `5ae948c` | 每次 query 前丢弃未读的旧答复（VISA 侧补 `clear()`） |
| `8f8d4f3` | 901050 的 DMM1/DMM2 按 VISA 资源串钉住 |
| `b7ae987` | 台架设备识别（GPM-8213 = PWA、IT87xx = ELD、跳过 ASRL 别名、UPS 走 FTDI）、UPS 按 SW 01_62 的 56 word 解析、关闭时逐个 close 串口 |

验证：worktree 与主检出 `test_manager.py` / `test_offline.py` 均 `ALL TESTS PASSED`，`unittest discover` 239 tests OK（worktree 用的是已提交的 step 表）。

**没有推上去的（工作区里他本人的改动）**：`apps/SkSB_FT/config.ini`（`connection_check = false` 调试态）、`variant.ini`（`role = engineer` 调试态）、`variants.csv`、`functional/901050/{test_step,limits}.csv`、`functional/905021/{test_step,limits}.csv`、未跟踪的 `test_step/final/`。
