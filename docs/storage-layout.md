# 目录与挂载说明

这份文档讲清楚：容器里有哪些目录、它们对应到主机上的哪里、默认名字是什么、怎么改。

---

## 1. 总览：一条路径从主机到容器

```yaml
volumes:
  - /volume1/software:/data/mount     # ① 你的软件目录 → 容器里的「挂载根」
  - ./appmanager-data:/data           # ② 程序自己的数据（数据库/图标/临时）
```

| 角色 | 容器内默认路径 | 对应主机（compose 示例） | 能不能丢 |
| --- | --- | --- | --- |
| 程序数据 | `/data`（`APP_DATA_DIR`） | `./appmanager-data` | 丢了会丢元数据（标签、权限、分享、历史），重扫可重建大部分 |
| 挂载根 | `/data/mount`（`APP_MOUNT_ROOT`） | `/volume1/software` | **不能丢**，这是软件本体 |

> `/data` 与 `/data/mount` 必须是两个独立挂载，不能是父子目录。
> 只挂 `/data` 的话，挂载根会落在 `/data/mount` 里，数据库就被同步到 NAS 上了。

---

## 2. 挂载根（`/data/mount`）下面有什么

```
/data/mount/                      ← 挂载根（mount_root）
├── 待整理/                       ← 受管目录：上传 / 监控下载的落点
├── 软件库/                       ← 受管目录：整理后的归档区
├── .appmanager/                  ← 受管目录：内部（回收站 / 去重隔离区）
│   ├── trash/
│   └── dupes/
└── software/                     ← 你自己的软件目录（来源，可以有很多个）
```

三个受管目录的默认名：

| 角色 | 默认目录名 | 环境变量 | 说明 |
| --- | --- | --- | --- |
| 待整理 | `待整理` | `APP_INBOX_DIR` | 落地即入库：往这里放文件（或上传、监控下载）就会触发扫描 |
| 软件库 | `软件库` | `APP_LIBRARY_DIR` | 整理（organize）的目标；**只出不进**，不参与导入 |
| 内部 | `.appmanager` | `APP_INTERNAL_DIR` | 回收站 `trash/`、去重隔离区 `dupes/`；扫描时忽略 |

> v0.2.0 及以前叫 `inbox` / `Z`。升级后第一次启动会自动把旧目录改名成 `待整理` / `软件库`，
> 并同步改写数据库里的路径前缀（`files.path`、`apps.target_dir`、操作记录、命名模板），
> 所以历史记录不会变成「文件缺失」。如果你用 `APP_INBOX_DIR=inbox` 这种环境变量**显式指定**了
> 旧名字，则不会被自动改名。

### `待整理/` —— 落地即入库

上传的分片先写到 `/data/tmp/uploads/`，校验通过后再移进 `待整理/`，然后入队扫描——
所以同步盘上不会出现半截文件。你手动往里丢安装包也一样会入库。

### `软件库/` —— 只出不进的归档区

整理会把文件按模板移到 `软件库/` 下面：

```
软件库/开发工具/PyCharm/安装包/windows/2024.3.1/x64/PyCharm_2024.3.1_windows_x64.exe
```

`软件库/` 永不主动导入（否则整理过的文件会被再次识别、越整理越乱）。它只在「对账」时被读。

### `.appmanager/` —— 内部目录

- `trash/` 回收站（同卷硬链接，几乎不占空间）
- `dupes/` 重复文件隔离区

扫描时整个目录都会被跳过。

### `software/`（以及任何来源目录）—— 只读的导入源

这是你自己的目录，程序只读不写。可以整个挂载根设为来源（路径填 `.`），也可以只设某个子目录
（填 `software`）；可以加多个来源。删掉来源配置只删配置，不动文件。

### 边界规则

| 规则 | 原因 |
| --- | --- |
| 来源不能指向 待整理 / 软件库 / .appmanager | 会自我循环导入 |
| 扫描来源时会跳过位于其内部的受管目录 | 防止把归档区当成新文件再扫一遍 |
| `.appmanager` 永远跳过 | 回收站里的文件不该被当成新软件 |

---

## 3. 程序数据（`/data`）下面有什么

```
/data/
├── db/
│   ├── appmanager.db            ← SQLite（WAL：还会带 -wal / -shm）
│   └── backup/                  ← 每次迁移前自动备份，保留最近 3 份
├── icons/                       ← 从安装包提取的图标（按 app id 分子目录）
└── tmp/
    ├── uploads/<upload_id>/     ← 分片上传的临时区（完成后清掉）
    └── watch-<id>-…             ← 链接监控的下载临时文件
```

这些都在 `APP_DATA_DIR` 下面，**绝对不要**挂到 `/data/mount` 里。

---

## 4. 本地开发时

```bash
export APP_DATA_DIR="$PWD/.devdata"
export APP_MOUNT_ROOT="$PWD/.devmount"
```

结构完全一样：`.devdata/{db,tmp,icons}`、`.devmount/{待整理,软件库,.appmanager}`。

---

## 5. 改名字

三个受管目录名都可以用环境变量改：

```yaml
environment:
  APP_INBOX_DIR: "收件箱"
  APP_LIBRARY_DIR: "软件库"
  APP_INTERNAL_DIR: ".appmanager"    # 建议别改，隐藏目录更清爽
```

改名注意：

1. 改名不会自动搬已有文件（只有 `inbox`/`Z` → `待整理`/`软件库` 这一对默认名有自动迁移）。
   要搬就停服务后手动 `mv`，再启动。
2. 目录名不能含 `/`、`\`，也不能是 `.` 或 `..`。
3. 界面里出现目录名的地方（初始化、来源校验提示、任务结果里的路径）会跟着用新名字。

`software` 不是受管目录，它就是「你的一个来源」，在界面里添加来源时填路径即可。

---

## 6. 环境变量速查

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `APP_MOUNT_ROOT` | `/data/mount` | 用户数据挂载根（挂载点） |
| `APP_DATA_DIR` | `/data` | 程序数据根（db / icons / tmp） |
| `APP_INBOX_DIR` | `待整理` | 待整理目录名（相对挂载根） |
| `APP_LIBRARY_DIR` | `软件库` | 软件库目录名（相对挂载根） |
| `APP_INTERNAL_DIR` | `.appmanager` | 内部目录名（相对挂载根） |
| `APP_DATABASE_URL` | `sqlite:////data/db/appmanager.db` | 可换 PostgreSQL |
| `APP_WORKER_ENABLED` | `true` | 关掉后只跑 API，不执行任务 |
| `APP_SCAN_INTERVAL_MINUTES` | `30` | 来源未单独设置时的默认扫描间隔 |
