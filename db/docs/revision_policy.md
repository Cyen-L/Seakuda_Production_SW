================================================================================
 revision —— 工站软件 + 测试设置的一次发布
================================================================================
日期：2026-10-20
状态：**已实施**（脚本 revision_migration.sql；五个测试工站已改为写入 revision_ver）
适用：BS / PC / WD / FT / HP（BC 只登记装配事实，不盖版本号；BTS 不纳入，见 §7）


1. 为什么有 revision
--------------------------------------------------------------------------------
产线的一台工站由两样东西共同决定「它怎么测」：

  - 工站的软件（exe / 代码）；
  - 它的测试设置（其余工站是 config.ini 里的 [test] / [hipot] / [ground]，
    FT 是 variant.ini 指向的测试程序：步骤表、limits.csv、devices.csv）。

只要其中任何一样变了，同一颗电池/同一台成品的判定就可能变。所以两者合起来
**作为一个整体发布**，这个整体就叫 revision：换软件、换步骤表、改一行限值，
都要发一个新的 revision。

结果表里每一行都写着它当时用的是哪个 revision，于是：

  - 「这台成品是哪个版本的工站在什么参数下判的」可回答：版本号 → 台账的
    `git_ref`（构建）+ `changes`（这一版改了什么）；
  - 两次判定不一致时，先比 revision —— 参数变没变一眼能看出来（比 `settings_sha256`）；
  - 客户/审核问「上个月那批用什么标准测的」时，顺着版本号回到那个 tag，再对上
    台账里的 `changes`。


2. 值的形状
--------------------------------------------------------------------------------
**每站一个号码，从 1 开始，只增不减**：

    station = 'hp', ver = 1      HP 站第 1 次发布
    station = 'hp', ver = 2      第 2 次（例如只改了 [hipot] 的电压）
    station = 'bs', ver = 1      BS 站自己的第 1 次 —— 与 HP 的 1 无关

主键是 **(station, ver)**：两个工站可以有同一个号码，它们是不同的发布。
工站代号与库里的 station 列一致：bs / pc / wd / bc / ft / hp。

**FT 例外：一个程序一个代号**（2026-12-09 起）。FT 的发布包按型号拆开，每个包只
带一个测试程序，所以号码按程序各自计数，代号写成 `ft-<test_type>-<model>`：

    station = 'ft-pcba-905051',  ver = 1   Seakuda Functional Test - PCBA - 905051 - Rev1
    station = 'ft-functional-902051', ver = 1   另一个程序，自己的 1

结果表没有程序列，连接时用结果自己的 `test_type` 和被测单位的型号（`item.model_id`）推出代号：

    JOIN item i ON i.id = f.item_id
    JOIN revision r ON r.station = 'ft-' || lower(f.test_type) || '-' || i.model_id
                   AND r.ver = f.revision_ver

2026-12-09 之前（FT 拆成按程序发号之前）写的行归在旧的单一代号 `'ft'` 下，
按 `f.produced_on < DATE '2026-12-09'` 区分（`db/sql/preflight_checks.sql` 第 8 条）。

因为结果表里**没有 station 列**，所以 `revision_ver` 与台账连接时必须写明是哪站：

    JOIN revision r ON r.station = 'bs' AND r.ver = b.revision_ver

漏写 station 会把别站的同号 revision 混进来 —— 这是这套号码唯一的坑。


3. 发布流程（四步，缺一不可）
--------------------------------------------------------------------------------
(1) 改 revision（都是 version.txt 里的 `REVISION = n`）
    FT：`apps\SkSB_FT\variants.csv` 的 revision 列；build.bat 打包时把该程序的号码写进
    发布包 `version.txt` 的 `REVISION` 行（variant.ini 也写着同一个号码）。
    其余工站：`apps\<App>\version.txt` 的 `REVISION = n`（build.bat 原样带进发布包）。
    必须是整数：写 `2`，不要写 `v2` / `2.0`。窗口标题只显示 revision（如 `... Rev1`）。

(2) 登记台账（在库里插一行）
    **不用手写**：这条语句里的 `git_ref`、`settings_sha256`、`app_version` 都能从仓库读出来，
    让脚本生成（默认只打印，`--apply` 才落库）：

      $ env\Scripts\python.exe db/ops/register_revision.py hp --changes "ACW 电压 1.500→1.600，其余不变"
      $ env\Scripts\python.exe db/ops/register_revision.py hp --apply --released-at "2026-11-03 09:20+08" ^
            --changes "ACW 电压 1.500→1.600，其余不变"

      rem FT：从发布包登记，脚本自己核对包里是不是这个程序
      $ env\Scripts\python.exe db/ops/register_revision.py ft-pcba-905051 ^
            --release "release\Seakuda Functional Test - PCBA - 905051 - Rev1" --changes "905051: limits.csv LCD_5V 4.5→4.6"

    它读发布包的 `version.txt`（REVISION 与 VERSION）、`git rev-parse HEAD` 与设置指纹，
    用 `seakuda` 连接（工站角色只能读台账），已存在的 `(station, ver)` 不动。
    仍需指定行号时用 `--ver`。FT 的设置指纹覆盖 `variant.ini` 本身 + 该程序目录下的
    所有文件 + `test_step\limits.csv`。

    手写时是这样一条（**以后每次发布都是这一条**）：

      INSERT INTO revision (station, ver, released_at, git_ref, settings_sha256, app_version, changes)
      VALUES ('hp', 2, '2026-11-03 09:20+08', 'a1b2c3d',
              '<sha256>', '1.0.0', 'ACW 电压 1.500→1.600，其余不变');

    - `git_ref`：这次交付的提交号或 tag。**它是版本号回到代码的唯一线索**，别留空。
      建议发布即打 tag（`hp-2` 这种），tag 名和 ver 对得上。
    - `app_version`：这一版 `apps\<App>\version.txt` 的 VERSION 号码（2026-11-06 加的列）。
      它和 `git_ref` 并排：一个说"哪个提交"，一个说"交付记录里写的哪个版本"。
      10-20 那五行留 NULL —— `version.txt` 是 11-06 才有的，回填只能是编的。
    - `changes`：相对上一个 revision 改了什么，一两行。参数的原文不存这里 ——
      参数在构建里（config.ini 随包交付，见 §7 的代价）。
    - `settings_sha256`：把这一版的实际设置算个指纹，用来抓"有人改了没发版"。
      算法在 `shared/release.py`，脚本已经代算了；手工核对时：

        $ env\Scripts\python.exe -c "from shared import release; print(release.fingerprint(r'apps/SkSB_HP/config.ini','hp')[0])"

      它只覆盖**与机器无关**的设置（[detection] 的 hold_seconds/weight、[test]、
      [hipot]/[ground]、WD 的 products/*.json 与 battery_spec.json 的哈希），
      刻意不含路径、camera_index、COM 口、口令 —— 否则每台机器都会误报。

    **首批五条已经写在 `db/sql/seed_revisions.sql` 里**（BS/PC/WD/FT/HP 各 ver=1，
    2026-10-20 的落地版本），连同指纹一起生成好了。要新增一次发布，复制其中一段、
    改 ver / 日期 / git_ref / changes，重算 sha256 即可。

(3) 打包交付
    交付的文件夹里带上这份 config.ini。建议同时打 git tag。
    `build.bat` 会把 app 的整个 version.txt 写在 exe 旁边（标题、VERSION、REVISION、
    Built 日期与完整 changelog），工站读的就是这一份，git_ref 之外的构建信息也看它。

(4) 更新交付记录
    在哪台 PC、什么时候换上去的 —— 台账的 released_at 是"进产线的时间"，
    不是"录这一行的时间"，两者不同请以进产线为准。


4. 工站侧的行为
--------------------------------------------------------------------------------
  - 每写一行结果，就带上 version.txt 里的 REVISION 号码（读一次，同一行与其
    排队的副本一定一致）；窗口标题只显示这个 revision。
  - **version.txt 没有 REVISION、或不是整数时，工站不让开始测**（BS 提示框、PC 提示框、
    FT 的 Start 灰掉并在 tooltip 里说明、HP 状态栏、WD 的 StartBlocked）。
    理由：宁可当场停下来改一行，也不要悄悄写一行没有版本的结果 ——
    那种行事后无法与任何一次发布对上。
  - **不做**「台账里查不到就不让测」：BS / HP 会离线排队，如果靠库里的台账
    卡住，断网时就变成永久失败、队列卡死（和 hp_detail 权限那次同类）。
  - **在线时顺手对一次指纹**（BS / HP 在同步缓存时，`shared/release.py` 的
    `check_ledger()`）：本机设置算出来的 sha256 与台账不一致，就往 Log 里写一条
    "改了设置却没发版"。只报警、不拦开工 —— 半夜停线的代价比一条警告大。
    其它站用 `db/ops/check_specs.py --station ft --config ...` 单独查。

  所以升级每一台现场工站时，**确认 exe 旁的 version.txt 里有 `REVISION = 1` 再启动**
  （发布包由 build.bat 写好），否则它会拒绝开工。源码树里每个 app 的 version.txt
  同样带着这一行。


5. 核对（审计用）
--------------------------------------------------------------------------------
  结果表里出现、但台账里没有的版本（**注意 station 必须进 join**）：

      SELECT r.station, r.revision_ver, count(*) AS rows
        FROM (
              SELECT 'bs' AS station, revision_ver FROM bs_result
              UNION ALL SELECT 'pc', revision_ver FROM pc_result
              UNION ALL SELECT 'wd', revision_ver FROM wd_result
              UNION ALL SELECT 'ft', revision_ver FROM ft_result
              UNION ALL SELECT 'hp', revision_ver FROM hp_result
             ) r
       WHERE r.revision_ver IS NOT NULL
         AND NOT EXISTS (SELECT 1 FROM revision v
                          WHERE v.station = r.station AND v.ver = r.revision_ver)
       GROUP BY 1, 2
       ORDER BY 1, 2;

  期望：0 行。有输出说明有工站在用没登记的版本 —— 补登记，或查清是谁改了
  config.ini。这条查询也在 preflight_checks.sql 里（第 8 条）。

  某站的发布史，以及两个 revision 的设置有没有变：

      SELECT ver, released_at, git_ref, left(settings_sha256, 12) AS fingerprint, changes
        FROM revision WHERE station = 'hp' ORDER BY ver;
      -- 相邻两行指纹相同 = 这一版只换了代码，没动设置

  revision 覆盖率的日常观察（有多少行还没版本 —— 只可能是本机制上线前的历史行）：

      SELECT 'bs' AS station, count(*) FILTER (WHERE revision_ver IS NULL) AS no_revision,
             count(*) AS total FROM bs_result
      UNION ALL SELECT 'pc', count(*) FILTER (WHERE revision_ver IS NULL), count(*) FROM pc_result
      UNION ALL SELECT 'wd', count(*) FILTER (WHERE revision_ver IS NULL), count(*) FROM wd_result
      UNION ALL SELECT 'ft', count(*) FILTER (WHERE revision_ver IS NULL), count(*) FROM ft_result
      UNION ALL SELECT 'hp', count(*) FILTER (WHERE revision_ver IS NULL), count(*) FROM hp_result;


6. 六个工站各自的位置
--------------------------------------------------------------------------------
  工站   写入的表        revision 放在     指纹覆盖哪些设置
  ------ -------------- ----------------- ----------------------------------
  BS     bs_result      version.txt       无 config 设置；battery_spec.json 的哈希
  PC     pc_result      version.txt       [detection] 的 hold_seconds / weight
                                          + battery_spec.json 的哈希
  WD     wd_result      version.txt       products/*.json 的哈希
  FT     ft_result      每个发布包的       variant.ini 的值 + 该程序目录（步骤表、图片、
        （ft-<type>-<model>） version.txt  limits.csv、devices.csv）的哈希
                        （按程序发号）     + test_step\limits.csv 的哈希
  HP     hp_result      version.txt       [test] + [hipot] + [ground] 整段
  BC     （不盖）        version.txt       [ui] / [labels]（只登记台账，便于追溯装配软件）
  BTS    （不纳入）      version.txt       ——

  所有工站（含 BC / BTS / SkSB_Main）的 version.txt 都是同一格式：第一行应用名，
  接着 `VERSION = x.y.z`、`REVISION = n`，空一行后是 changelog。build.bat 校验
  这两个数，并把整份文件写进发布包、加上 `Built yyyy-MM-dd`。config.ini 不再放
  revision。

  BC 的发布也登记（station = 'bc'），但不往 item / composition 上盖号：一行成品
  会装很多个件，盖上去就是把同一个号复制 n 份，而它属于"一次装配"而不是"每一个
  零件"。要查"这台成品是哪个版本装的"，看 registered_at + 台账里那一刻有效的
  revision。


7. 不做的（以及代价）
--------------------------------------------------------------------------------
  - **revision_ver 不加外键**。BS / HP 离线排队，未登记的版本一旦被外键拒绝，
    这一行测量就永远传不上去（只会在队列里重试失败）。宁可让台账滞后，也不让
    已测出的数据写不进库。
  - **不改 NOT NULL**。表里已有历史行（且老版本工站还在现场），NOT NULL 会让
    老版本直接写不进。NULL 的含义被固定为"revision 机制上线前的行"，
    新行为 NULL 只可能是有人绕过了工站。
  - **明细表不盖号**（ft_detail / hp_detail / wd_detail / pc_image）：它们跟着
    头行走，抄一份只会两处不一致。
  - **不存 settings_text**（2026-10-20 决定，原来是有的）。台账只留版本号、时间、
    `git_ref`、`changes` 和 `settings_sha256`。代价要说清楚：**config.ini 不在 git
    里**（它被 gitignore，里面有数据库口令），所以 HP 的 `[hipot]` / `[ground]`
    程序、FT 的 `[bench]` 这些**只存在于配置里的参数，事后无法从台账读回来**。
    想找回旧参数，只有两个去处：那台工站 PC 上的旧 release 文件夹，或者
    交付记录里留的配置副本。**建议发布时把 config.ini 复制一份进交付记录**。
    FT 的程序在 `variant.ini`、revision 在 `version.txt` 里，都随发布包走、也被指纹覆盖。
  - **PCBA 变体没有结果行**。PCBA 在供应商现场测试、不连库，结果只写
    `data\pcba\<model>\<serial>_r<revision>.csv`，所以台账里虽然登记了
    `ft-pcba-905051` 的号，却没有任何行去 join 它。那批板子的"哪版判的"要从 CSV
    文件名里读 —— 这是已知口径，不是漏登记。
  - **BTS 不纳入**。它 2026-11-06 已纳入 git（`aad0638`），`build.bat` 也会打包它，
    但它仍然不是产线工站：结果只写自己的 `results\`，库里没有表。
    FT（现在是按程序拆开的若干包）是它的替代者；BTS 只作为工程师台架工具存在，
    要重新启用它做产线记录，先给它建表和 revision 段，再谈发号。
  - 测试设置**运行时仍然只读本地文件**（config.ini / variant.ini），不从库里下发。
    为什么不搬进库见 `test_settings_proposal.md`。
