# 运维基建：备份 / NTP / 参数

适用：`seakuda-production-server`（Ubuntu 26.04，PostgreSQL 18，8GB RAM，`production_db` @ 192.168.100.2）
所有命令在服务器上以有 `sudo` 的账号执行。

---

## 1. 备份

备份已通过 `db/ops/deploy_ops.sh` 部署（每日 pg_dump + 每周 pg_basebackup + WAL 归档）。三层设计如下：

### 1.1 每日逻辑备份（简单、可单表恢复）

`db/ops/backup_production_db.sh` 已提供（相对仓库根）。部署：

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

### 1.3 WAL 归档（做到"任意时间点恢复"）

编辑 `/etc/postgresql/18/main/postgresql.conf`：

```
wal_level = replica
archive_mode = on
archive_command = 'test ! -f /var/backups/postgresql/wal/%f && cp %p /var/backups/postgresql/wal/%f'
archive_timeout = 300
```

```bash
sudo mkdir -p /var/backups/postgresql/wal && sudo chown postgres:postgres /var/backups/postgresql/wal
sudo systemctl restart postgresql          # archive_mode 需要重启
```

> 只做 1.1（pg_dump）也能恢复，但会丢最近一天的数据；1.2 + 1.3 才能恢复到最后一次提交。

---

## 2. NTP 对时（chrony）

全产线的时间戳（`TIMESTAMPTZ`）依赖时钟一致，方案里预留了 NTP 端口但没配置。

```bash
sudo apt install -y chrony
sudo nano /etc/chrony/chrony.conf
```

```
# 上游时间源（按现场选一个）
pool ntp.ubuntu.com iburst
# 若本机还要给产线终端/交换机提供时间：
allow 192.168.100.0/24
```

```bash
sudo systemctl restart chrony
chronyc tracking        # 看 System time / Last offset 是否收敛
chronyc sources -v
```

> 客户端（终端/交换机）指向 `192.168.100.2`；防火墙放行 UDP 123：
> `sudo ufw allow from 192.168.100.0/24 to any port 123 proto udp`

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
