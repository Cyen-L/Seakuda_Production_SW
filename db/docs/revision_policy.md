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
  - 它的测试设置（config.ini 里的 [test] / [hipot] / [ground]，
    FT 还包括 steps_csv 指向的步骤表和 limits.csv）。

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

因为结果表里**没有 station 列**，所以 `revision_ver` 与台账连接时必须写明是哪站：

    JOIN revision r ON r.station = 'bs' AND r.ver = b.revision_ver

漏写 station 会把别站的同号 revision 混进来 —— 这是这套号码唯一的坑。


3. 发布流程（四步，缺一不可）
--------------------------------------------------------------------------------
(1) 改 config.ini
    把 [app] revision 改成新的号码（WD 是 [App]，它的段名是大写，见 §6）。
    必须是整数：写 `2`，不要写 `v2` / `2.0`。

(2) 登记台账（在库里插一行）
    **不用手写**：这条语句里的 `git_ref`、`settings_sha256`、`app_version` 都能从仓库读出来，
    让脚本生成（默认只打印，`--apply` 才落库）：

      $ env\Scripts\python.exe db/ops/register_revision.py hp --changes "ACW 电压 1.500→1.600，其余不变"
      $ env\Scripts\python.exe db/ops/register_revision.py hp --apply --released-at "2026-11-03 09:20+08" ^
            --changes "ACW 电压 1.500→1.600，其余不变"

    它读 `[app] revision`（WD 是 `[App]`）、`apps\<App>\version.txt`、`git rev-parse HEAD`
    与设置指纹，用 `seakuda` 连接（工站角色只能读台账），已存在的 `(station, ver)` 不动。
    BC 没有 revision 段，要 `--ver` 指定行号。

    手写时是这样一条（**以后每次发布都是这一条**）：

      INSERT INTO revision (station, ver, released_at, git_ref, settings_sha256, app_version, changes)
      VALUES ('hp', 2, '2026-11-03 09:20+08', 'a1b2c3d',
              '<sha256>', '1.0.0', 'ACW 电压 1.500→1.600，其余不变');

    - `git_ref`：这次交付的提交号或 tag。**它是版本号回到代码的唯一线索**，别留空。
      建议发布即打 tag（`hp-2` 这种），tag 名和 ver 对得上。
    - `app_version`：这一版 `apps\<App>\version.txt` 的号码（2026-11-06 加的列）。
      它和 `git_ref` 并排：一个说"哪个提交"，一个说"工站标题/交付记录里写的哪个版本"。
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
    交付的文件夹里带上这份 config.ini（里面有新号码）。建议同时打 git tag。
    `build.bat` 会把 version.txt 写在 exe 旁边，git_ref 之外的构建信息看它。

(4) 更新交付记录
    在哪台 PC、什么时候换上去的 —— 台账的 released_at 是"进产线的时间"，
    不是"录这一行的时间"，两者不同请以进产线为准。


4. 工站侧的行为
--------------------------------------------------------------------------------
  - 每写一行结果，就带上 config.ini 当前的 revision 号码（读一次，同一行与其
    排队的副本一定一致）。
  - **config.ini 没写、或写的不是整数时，工站不让开始测**（BS 提示框、PC 提示框、
    FT 的 Start 灰掉并在 tooltip 里说明、HP 状态栏、WD 的 StartBlocked）。
    理由：宁可当场停下来改一行配置，也不要悄悄写一行没有版本的结果 ——
    那种行事后无法与任何一次发布对上。
  - **不做**「台账里查不到就不让测」：BS / HP 会离线排队，如果靠库里的台账
    卡住，断网时就变成永久失败、队列卡死（和 hp_detail 权限那次同类）。
  - **在线时顺手对一次指纹**（BS / HP 在同步缓存时，`shared/release.py` 的
    `check_ledger()`）：本机设置算出来的 sha256 与台账不一致，就往 Log 里写一条
    "改了设置却没发版"。只报警、不拦开工 —— 半夜停线的代价比一条警告大。
    其它站用 `db/ops/check_specs.py --station ft --config ...` 单独查。

  所以升级每一台现场工站时，**先写好 [app] revision（`revision = 1`）再启动**，
  否则它会拒绝开工。config.ini.example 已经带了这一行。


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
  BS     bs_result      [app] revision    无 config 设置；battery_spec.json 的哈希
  PC     pc_result      [app] revision    [detection] 的 hold_seconds / weight
                                          + battery_spec.json 的哈希
  WD     wd_result      [App] revision    products/*.json 的哈希
  FT     ft_result      [app] revision    [test] 整段 + 步骤表与 limits.csv 按哈希钉住
  HP     hp_result      [app] revision    [test] + [hipot] + [ground] 整段
  BC     （不盖）        ——                [ui] / [labels]（只登记台账，便于追溯装配软件）
  BTS    （不纳入）      ——                ——

  WD 的段名是大写 [App]（这个工具的所有段名都大写：`[Scan]` / `[Products]` /
  `[PostgreSQL]`），键名仍然是 revision。刻意不为它另起一个 [app] 段 —— 同一个
  文件里出现 `[App]` 和 `[app]` 只会让人写错。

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
    程序、FT 的 `[test]` 这些**只存在于配置里的参数，事后无法从台账读回来**。
    想找回旧参数，只有两个去处：那台工站 PC 上的旧 release 文件夹，或者
    交付记录里留的配置副本。**建议发布时把 config.ini 复制一份进交付记录**。
  - **BTS 不纳入**：它不在 git 里（`.gitignore` 第 35 行），库里也没有表，员工
    只是 CSV 里的自由文本。已确认不在产线使用，保持原样；FT 是它的替代者。
    以后若要重新启用它，先把它纳入版本管理，再谈 revision。
  - 测试设置**运行时仍然只读 config.ini**，不从库里下发。为什么不搬进库见
    `test_settings_proposal.md`。
