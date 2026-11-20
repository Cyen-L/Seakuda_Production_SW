# 运维基建：备份 / NTP / 参数

适用：`seakuda-production-server`（Ubuntu 26.04，PostgreSQL 18，8GB RAM，`production_db` @ 192.168.100.2）
所有命令在服务器上以有 `sudo` 的账号执行。

---

## 1. 备份

备份已通过 `db/ops/deploy_ops.sh` 部署（每日 pg_dump + 每周 pg_basebackup + WAL 归档）。三层设计如下：

### 1.1 每日逻辑备份（简单、可单表恢复）

`db/ops/backup_production_db.sh` 已提供（相对仓库根）。默认 dump **两个库**：
`production_db` 和 `metabase_app`（Metabase 自己的应用库；库不存在时自动跳过）。
部署：

```bash
sudo cp db/ops/backup_production_db.sh /usr/local/bin/
sudo chmod +x /usr/local/bin/backup_production_db.sh
sudo mkdir -p /var/backups/postgresql/production_db
sudo -u postgres /usr/local/bin/backup_production_db.sh   # 先手动跑一次验证
```

加定时任务（`sudo crontab -e`）：

```
59 23 * * * /usr/local/bin/backup_production_db.sh >> /var/log/pg_backup.log 2>&1
59 23 * * 0 sudo -u postgres pg_basebackup -D /var/backups/postgresql/base/$(date +\%F) -Ft -z -P >> /var/log/pg_basebackup.log 2>&1
```

> crontab 里 `%` 必须写成 `\%`（所以是 `$(date +\%F)`）；两条都在 23:59，周日会同时跑 `pg_dump` 与 `pg_basebackup`。

> 保留 14 天；数据库很小时开销可忽略。若要把备份放到**另一台机器**，再在脚本末尾加
> `scp`/`rsync` 到跳板机或 NAS —— 备份与数据库同盘是常见的坑。

### 1.2 每周物理基础备份（PITR 的起点）

```bash
sudo mkdir -p /var/backups/postgresql/base
sudo -u postgres pg_basebackup -D /var/backups/postgresql/base/$(date +%F) -Ft -z -P
```

周日 23:59 那次只有在服务器开机时才会跑。2026-11-08 整机停了两天（11-08 06:20 → 11-10 06:17 UTC），
那周的物理备份被整周跳过，看板 `Base Backup Age` 因此涨到 12 天（1.71 weeks）。
`db/ops/base_backup_if_due.sh` 是每日 23:30 的补跑守卫：最新 base backup 达到 8 天
（与 `check_backup_health.sh` 的 `MAX_BASE_AGE_D` 同阈值）才真正跑一次，正常周里一直跳过，
所以不会与周日那条重复：

```
30 23 * * * /usr/local/bin/base_backup_if_due.sh >> /var/log/pg_basebackup.log 2>&1
```

`sudo bash db/ops/install_backup_checks.sh` 会把它和 1.4 的健康检查一起装上（幂等、不重启 PostgreSQL）。

### 1.3 WAL 归档（做到"任意时间点恢复"）

编辑 `/etc/postgresql/18/main/postgresql.conf`：

```
wal_level = replica
archive_mode = on
archive_command = 'test ! -f /var/backups/postgresql/wal/%f && cp %p /var/backups/postgresql/wal/%f'
archive_timeout = 1800
```

```bash
sudo mkdir -p /var/backups/postgresql/wal && sudo chown postgres:postgres /var/backups/postgresql/wal
sudo systemctl restart postgresql          # archive_mode 需要重启
```

> 只做 1.1（pg_dump）也能恢复，但会丢最近一天的数据；1.2 + 1.3 才能恢复到最后一次提交。
>
> `archive_timeout` 原来是 300（5 分钟），2026-11-18 改成 1800（30 分钟）：它每到一个周期就
> **强制切一个 16MB 段**归档，库里没写满时那段几乎全是零填充。实测 300 时每天 288 段
> = 4.6GB/天，而真实 WAL 只有 29MB/天，六周就把 233G 的盘吃掉 130G。1800 把 RPO 放到 30 分钟，
> 生成量降到约 0.77GB/天。想再省可以继续放大，但不要设 0——库闲时一个段可能要十几小时才写满，
> RPO 会跟着变成"半天"。

### 1.3.1 WAL / base backup 的保留（2026-11-18 新增）

`db/ops/prune_wal_archive.sh` → `/usr/local/bin/prune_wal_archive.sh`，每天 23:40 跑：

```
40 23 * * * /usr/local/bin/prune_wal_archive.sh >> /var/log/pg_prune_wal.log 2>&1
```

- `KEEP_DAYS=14`（与 dump 的保留对齐）、`KEEP_BASE=2`（留最近两份完整 base backup）。
- 真正能删到哪一天，取 **"14 天前"** 与 **"最老那份 base backup 的前一天"** 中较早的那个：
  WAL 只有用来前滚还留着的 base backup 才有意义，早于这个下限的段永远放不出来，直接删。
- 没有一份完整 base backup（缺 `backup_manifest`）时**拒绝删除**，要 `FORCE=1` 才强删。
- 手动看一眼会删什么：`sudo /usr/local/bin/prune_wal_archive.sh --dry-run`。

> 2026-11-18 就是这个缺口：dump 有 14 天保留、base 留 6 份，但 WAL 从来没人删，
> 从 2026-10-05 堆到 8325 段（130G）。当天手工删了 11-13 之前的 6771 段 + 4 份旧 base
> backup，盘从 139G used / 82G free 回到 34G / 188G free。

### 1.4 备份健康检查（2026-10-19 已部署）

`db/ops/check_backup_health.sh` → `/usr/local/bin/check_backup_health.sh`

每 1 小时（每小时第 20 分）检查：

- 最新 dump 的年龄、大小、能否被 `pg_restore -l` 读出
- dump 保留份数（≥ 7）、最新 base backup 年龄（≤ 8 天）
- `archive_mode`、WAL 归档数量与最近归档时间、归档体积（> `MAX_WAL_GB`=40G 警告）
- `pg_stat_archiver.failed_count` 是否较上次增长
- 备份盘剩余空间（≤ 20% 警告、≤ 10% 严重；`MIN_FREE_WARN_PCT` / `MIN_FREE_PCT`）

结果写 `/var/log/pg_backup_health.log`，异常同时进 syslog（tag `pg_backup_health`）；
退出码 0/1/2 = OK/WARN/CRIT。

```bash
sudo bash db/ops/install_backup_checks.sh   # 安装脚本 + cron（幂等，不重启 PG）
sudo /usr/local/bin/check_backup_health.sh  # 手动跑一次
```

### 1.5 恢复演练（2026-10-19 已部署）

`restore_drill.sh` 把最新 dump 恢复到一个临时库 `production_db_drill`，核对表数、
关键表行数和 `composition` 唯一性，然后删掉临时库 —— **不碰生产库**。

- 每月 1 日 03:17 自动跑（root cron），日志 `/var/log/pg_restore_drill.log`
- 手动：`sudo /usr/local/bin/restore_drill.sh`（`--keep` 保留临时库）
- 2026-10-19 首次演练通过：153 item / 9130 ft_detail，与生产一致

### 1.6 异地备份（未部署）

`db/ops/sync_backup_offsite.sh` 已写好，但**还没有异地设备**，未装 cron。
等 NAS / 备用机到位后按脚本头部说明配置 `DEST`、SSH key 和 cron。

---

## 2. NTP 对时（chrony）

服务器**已经在用 chrony 对时**（上游是 Canonical NTP，经它自己的 WiFi 上行；
2026-10-19 实测 stratum 3、偏移 < 1 ms）。产线内网 `192.168.100.0/24` 没有外网，
所以从 2026-10-19 起由这台服务器给内网供时：

`/etc/chrony/conf.d/seakuda-lan.conf`

```
allow 192.168.100.0/24
```

```bash
sudo ufw allow from 192.168.100.0/24 to any port 123 proto udp
sudo systemctl restart chrony
chronyc tracking            # Stratum 3、Leap status Normal
ss -lunp | grep :123        # 应看到 0.0.0.0:123
```

各工站（Windows）把时间源指向服务器：

```cmd
w32tm /config /manualpeerlist:192.168.100.2 /syncfromflags:manual /update
Restart-Service w32time
w32tm /stripchart /computer:192.168.100.2 /samples:3
```

> 若将来服务器失去上游，`allow` 不会让 chrony 拿未校准的本地钟去服务客户端
> （客户端会看到 stratum 16）；这是有意的，避免把漂移悄悄传给全厂。
> 需要"即使断上游也继续供时"时再加 `local stratum 10`。

---

## 3. 参数（8GB 内存）

**当前参数与 8GB 匹配，暂不需要改**（缓存命中率实测 ~99.9%，数据量很小）：

| 参数 | 现值 | 8GB 评价 |
|---|---|---|
| shared_buffers | 1GB | 合理（~12%） |
| effective_cache_size | 4GB | 合理（~50%） |
| maintenance_work_mem | 128MB | 够用 |
| work_mem | 8MB | 够用 |
| max_connections | 30 | API 场景够用 |

**若将来硬件升级**（采购单写的是 Dell R740 / 64GB），按新内存重设并重启：

| 参数 | 64GB 建议 |
|---|---|
| shared_buffers | 16GB |
| effective_cache_size | 48GB |
| maintenance_work_mem | 1GB |
| work_mem | 16–32MB |

> 修改方法：`sudo nano /etc/postgresql/18/main/postgresql.conf` → `sudo systemctl restart postgresql`。
> `listen_addresses='*'` 与 `pg_hba` 的 `192.168.100.0/24` 放行，可视需要收紧到只允许 API 源。
