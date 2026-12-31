# App Manager 详细设计

> **目录名说明**：本文成稿时受管目录叫 `inbox` / `Z`、挂载根是 `/data/mount`；后续已把受管目录统一为 `待整理` / `软件库`
> （`.appmanager` 不变），挂载根挪到容器根下的 `/mount`（与 `/data` 并列）。见 [storage-layout.md](storage-layout.md)。文中旧名仅作历史记录。


自托管 NAS 软件库管理服务。扫描 Synology Drive / 飞牛同步目录，解析安装包元数据与图标，归档到统一目录结构，并提供 React Web UI 进行浏览、搜索、筛选、整理、分享与权限管理。

- 文档版本：**v0.2**（骨架实现阶段 + P0/P1 修订）
- 技术栈：Python 3.12 + FastAPI + SQLAlchemy 2 + Alembic + SQLite/PostgreSQL；React 18 + TypeScript + Vite + Tailwind + shadcn/ui 风格组件
- 部署形态：单个 Docker 镜像，内置前端静态资源，支持 `linux/amd64` 与 `linux/arm64`
- 修订依据：《v0.1 设计评审》P0-1 ~ P0-5、P1-1 ~ P1-15、P2 精选项，逐条对照见附录 A

---

## 0. v0.1 → v0.2 变更摘要

| 编号 | 章节 | 变更 | 原因 |
| --- | --- | --- | --- |
| C-01 | §2.2 / §14 / §15 | 引入 Alembic，启动自动 `upgrade head` + 迁移前自动备份 | 无迁移方案会让用户数据无法平滑升级（P0-1） |
| C-02 | §3.2 jobs | 新增 `available_at` / `lease_until` / `claimed_by`；索引调整 | 退避与认领需要一个真实字段；僵尸任务需可回收（P0-2 / P1-8） |
| C-03 | §7.1 | claim 改为乐观锁（`rowcount` 判定）+ `BEGIN IMMEDIATE` + 租约心跳 + 启动回收 | 原 `WHERE id=(SELECT…)` 在多执行者下会重复认领（P0-2） |
| C-04 | §13-4 | `storage.resolve()` 给出完整算法：realpath 归一、`is_relative_to`、逐级 `lstat`、`O_NOFOLLOW` 打开 | 原表述无法阻止符号链接逃逸与 TOCTOU（P0-3） |
| C-05 | §6.3 / §7.4 | 整理改为**两阶段提交**（先记 `operations(started)` 再动盘），失败由 `reconcile` 收敛，不再依赖“尽力回滚” | 进程被 kill 会留下孤儿文件 + 幽灵记录（P0-4） |
| C-06 | §5.5 | 解析下沉到**子进程**，`setrlimit` + 超时 + 归档只列目录 | zip 炸弹 / 畸形 PE 会拖死 worker 与 API（P0-5） |
| C-07 | §3.2 users | 新增 `token_version`、`deleted_at`（软删除） | JWT 无法无状态失效；物理删除破坏审计链（P1-1 / P1-12） |
| C-08 | §3.2 upload_chunks | 分片状态独立成表，带每片 sha256 | JSON 数组每片全量重写，写放大（P1-2） |
| C-09 | §3.2 files / §4.4 | 新增 `dedup_state` + 重复文件聚合视图与处置动作 | 重复文件当前不可见也无法清理（P1-3） |
| C-10 | §3.2 apps / §6.1 / §8.2 | `apps.category` → **`apps.app_group`**；占位符 `{app_category}` → `{app_group}` | 与 `artifacts.category` 同名不同义（P1-4） |
| C-11 | §3.2 versions | 明确 `sort_key` 归一算法与 `is_latest` 重算时机 | `1.10` / `2024.1` / `未知` 无法可靠排序（P1-5） |
| C-12 | §8.7 | 新增**接口级权限矩阵** | 有权限枚举但无接口映射（P1-6） |
| C-13 | §8.5 / §12.3 | 分享改为 ticket 会话 + 首次请求计数；ticket 不再出现在 URL | Range 并发会重复扣次数；query 参数进日志（P1-7） |
| C-14 | §8.4 / §2.1 | 新增 `POST /sources` 合法性校验（禁止受管目录及其子目录） | `source_root` 选到 `Z/` 会自我循环导入（P1-9） |
| C-15 | §6.2 | 目录名不再使用 `app_id`，改为开发者短名 + 序号 | 内部 ID 漂移、对用户不友好（P1-10） |
| C-16 | §8.6 | 隐藏 App 的资源统一返回 **404** 而非 403 | 减少存在性枚举（P1-11） |
| C-17 | §10.1 / §10.4 | AI `base_url` 增加私网/link-local 拦截与显式放行开关 | 用户可配 URL = SSRF 面（P1-13） |
| C-18 | §4.3 / §8.4 | 新增一次性 `import_library`（从 `Z/` 导入后回到仅对账） | 老用户已有整理库无法入库（P1-14） |
| C-19 | §6.3 | 跨卷分支强制流式哈希（边复制边算） | 大文件默认不算哈希，跨卷校验无依据（P1-15） |
| C-20 | §6.1 / §6.2 | `{ext}` / `{ext_dot}` 消歧，默认模板统一用 `{ext_dot}` | 原设计会生成 `xxx.exe.exe` |
| C-21 | §6.2 / §3.2 artifacts | `artifacts` 补 `metadata JSON`（`compatible_*` 的落点） | 正文引用了不存在的字段 |
| C-22 | §12.4 | 同卷回收站改用硬链接（`os.link` + `unlink`） | 零成本、恢复快、减少同步事件 |
| C-23 | §8.8 | 新增 `/tags` CRUD、`POST /artifacts`（纯外链）、批量操作任务化、`/jobs/stream`（SSE）、`/system/backup` | API 缺口与长任务超时 |
| C-24 | §9.1 | 补 `/trash`、`/shares`、`/links` 路由 | API 已有一批页面没入口 |
| C-25 | §2.1 / §14 | 新增 `APP_AUTO_MIGRATE`、`APP_PARSE_TIMEOUT_SECONDS` 等环境变量；镜像依赖分层 | 运维可控性 |

---

## 1. 目标与非目标

### 1.1 v1 目标

1. 用户映射一个主机目录到容器，目录内是同步的软件文件，可能存在多级子目录。
2. 在 Web 端选择 `mount_root` 本身或某个子目录作为 `source_root`：
   - `source_root == mount_root` 时，`inbox/`、`Z/`、`.appmanager/` 位于同步范围内；
   - `source_root` 为子目录时，上述受管目录位于同步范围外，但仍在同一挂载卷内。
   - 界面必须明确显示 `inbox/`、`Z/` 当前是否参与同步。
3. 自动/手动扫描 `source_root` 与 `inbox/`，解析安装包信息，建立 App / Version / Artifact 数据。
4. 浏览器端完成浏览、搜索、筛选、排序、批量操作、下载、按分片续传上传。
5. 可配置命名模板，支持原地重命名与一键整理到 `Z/`；失败可收敛、可审计。
6. 多用户（管理员/普通用户）+ 细粒度操作权限 + 应用级隐藏 ACL（默认全部可见，后端强制过滤）。
7. 分享链接（口令、有效期、下载次数限制）、回收站、官方链接监控。
8. AI 识别：兼容 OpenAI Chat Completions 与 Anthropic Messages 两种协议，密钥加密存储，支持图标视觉识别。
9. **可升级**：数据库结构演进通过 Alembic 迁移完成，升级不丢数据（v0.2 新增，见 §14.4）。

### 1.2 v1 非目标

- 不做在线预览/在线安装、不做多租户、不做对象存储。
- 不实现网页 HTML 抓取式版本监控（v1 只支持直链条件请求与 JSON 接口）。
- 不做多 `source_root` 并行；同一时间只允许一个活动来源。
- 不在本机执行上传的安装包（只解析元数据）。
- 不内置全文搜索引擎（v1 使用 SQL `LIKE`，预留 FTS/外部搜索扩展点）。

---

## 2. 总体架构

```
┌────────────────────────── Docker 容器（单镜像） ──────────────────────────┐
│                                                                         │
│  FastAPI (uvicorn)                                                      │
│   ├─ REST /api/*                                                        │
│   ├─ SPA 静态资源（React build，非 /api 路径回退 index.html）            │
│   ├─ 认证 / 权限依赖（含 token_version 校验）                            │
│   ├─ 任务生产者（API、APScheduler）                                      │
│   └─ Worker 线程（DB 队列，租约认领，串行执行）                          │
│          │                                                              │
│          ├─ Scanner / Parser 子进程（exe/msi/zip/7z/apk/iso/dmg/pkg）     │
│          ├─ Naming / Organizer（两阶段 + reconcile）                     │
│          ├─ AI Client (OpenAI/Anthropic 兼容)                            │
│          └─ Link Watcher                                                │
│                                                                         │
│  Alembic（迁移，启动时执行）                                             │
│  SQLite (WAL) 或 PostgreSQL                                             │
└───────────────┬───────────────────────────────┬─────────────────────────┘
                │ bind mount                    │ bind mount
        /data（元数据、临时、图标、备份）   /data/mount（用户软件目录）
                                                ├─ source_root（可选子目录）
                                                ├─ inbox/
                                                ├─ Z/
                                                └─ .appmanager/
```

### 2.1 挂载与目录约定

| 路径 | 用途 | 是否受管 |
| --- | --- | --- |
| `/data/mount` | 唯一用户挂载点 `mount_root` | 否 |
| `/data/mount/inbox` | 上传与监控下载的收件箱，参与扫描 | 是 |
| `/data/mount/Z` | 整理后的软件库 | 是 |
| `/data/mount/.appmanager` | 回收站、重复文件暂存、内部临时 | 是，扫描时忽略 |
| `/data/db/appmanager.db` | SQLite（开发/默认） | 否，在 mount 之外 |
| `/data/db/backup/` | 迁移前自动备份（保留最近 3 份） | 否 |
| `/data/tmp` | 分片上传、下载中转、解析临时文件，绝不放进同步目录 | 否 |
| `/data/icons` | 提取出的图标缓存 | 否 |
| `/data/meta` | 解析器原始结果（`{file_id}.json`），DB 只存摘要 | 否 |

受管目录始终固定在 `mount_root` 下，而不是 `source_root` 下。原因是：

1. 保证同一卷内 `os.link` / `os.rename` 原子，移动/整理/删除不跨设备；
2. 用户选择子目录时，`inbox/`、`Z/` 不进入该子目录的同步范围；
3. 用户选择根目录时，受管目录参与同步，UI 明确提示“回收站内文件也会同步”。

扫描角色：

- `source_root`：导入。若受管目录嵌套在其内部，必须排除 `inbox/`、`Z/`、`.appmanager/`。
- `inbox`：导入。上传与监控下载落点。
- `Z`：仅用于对账（标记缺失/修复路径），不主动导入，避免整理后的文件被再次导入。**例外**：一次性 `import_library` 任务，成功后写入 `sources.z_imported_at`，不再重复。
- `.appmanager`：忽略。

**来源路径合法性（v0.2 新增）**：`sources.path` 必须满足

1. 解析后位于 `mount_root` 内（走 §13 第 4 条（`storage.resolve()`）的 `resolve()`）；
2. 不指向 `inbox/`、`Z/`、`.appmanager/` 及其任意子目录；
3. 目录存在且可读。

校验在 `POST/PATCH /sources` 与每次扫描前各做一次，失败返回中文可读错误（`code=source_path_invalid`）。

### 2.2 后端分层

```
app/
├─ main.py                 # FastAPI 实例、生命周期、SPA 托管
├─ config.py               # 环境变量
├─ db.py                   # Engine/Session、SQLite WAL、BEGIN IMMEDIATE 封装
├─ migrations/             # Alembic：env.py + versions/*
├─ alembic.ini
├─ models.py               # SQLAlchemy 模型
├─ schemas.py              # Pydantic v2 DTO
├─ security.py             # 密码哈希、JWT、权限、token_version
├─ api/                    # 路由层，只做参数校验与编排
├─ services/
│  ├─ storage.py           # 路径安全、目录布局、同步范围判断
│  ├─ scanner.py           # 扫描、去重、入库
│  ├─ parsers/             # 解析器注册表、子进程入口
│  ├─ naming.py            # 命名模板、清洗、预览
│  ├─ organizer.py         # 两阶段移动、校验、收敛
│  ├─ reconcile.py         # operations 收尾、Z 对账、路径漂移修复
│  ├─ jobs.py              # DB 队列、租约认领、handler 注册
│  ├─ ai.py                # OpenAI/Anthropic 兼容客户端 + 目标地址守卫
│  ├─ watcher.py           # 官方链接监控
│  └─ trash.py             # 回收站（硬链接优先）
└─ worker.py               # 独立 worker 入口（可选 docker 命令）
```

服务层不依赖 FastAPI 请求对象；API 层通过 `Session` 调用服务，便于测试与后台任务复用。

---

## 3. 数据模型

使用 SQLAlchemy 2.0 声明式模型，结构演进全部通过 Alembic 管理（§14.4）。所有时间统一 UTC 存储，前端按浏览器时区展示。`JSON` 字段在 SQLite 存 TEXT、在 PostgreSQL 存 JSONB。

### 3.1 实体关系

```
User 1─n ShareLink / UploadSession / OperationLog
Source 1─n File（files.source_id，首次发现来源）
Source 1─n Artifact（artifacts.source_id，产生该产物的事件来源）
App 1─n Version 1─n Artifact
App 1─n AppTag ─ Tag
App 1─n AppVisibility ─ User
File 1─n Artifact（正常情况下 1:0..1）
Artifact n─1 LinkWatch（监控下载产生时记录 watch_id 到 metadata）
Job 1─n OperationLog / 1─n Artifact（批量操作）
```

`files.source_id` 与 `artifacts.source_id` 语义不同：前者是“谁第一次发现这个文件”，后者是“哪次事件产生这个产物”（扫描来源或链接监控）。两者都可空（手动上传/外链产物为 null）。

### 3.2 表结构

#### users

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | int PK | |
| username | str unique | 登录名 |
| password_hash | str | bcrypt |
| role | str | `admin` / `user` |
| permissions | JSON | `{upload,edit,rename,organize,delete,manage_links,manage_users,manage_settings}`，admin 恒定全量 |
| is_active | bool | 禁用后不能登录，且 token 立即失效 |
| **token_version** | int default 0 | 改密/禁用/角色或权限变更时 `+1`；JWT 内 `ver` 与之比对 |
| **deleted_at** | datetime null | 软删除；非空即不可登录，但保留审计引用 |
| created_at / updated_at / last_login_at | datetime | |

> v0.2：删除用户改为软删除（`is_active=false, deleted_at=now`），因为 `operations.actor_id`、`share_links.created_by` 依赖它维持审计链。物理清除仅提供管理命令，且要求无引用。

#### settings

`key` 主键，`value` JSON，`updated_at`。用于 AI 配置、命名模板、整理模板、扫描间隔、回收站保留天数、分享默认值等。敏感值（API Key）以 Fernet 加密后存入。

#### sources

| 字段 | 说明 |
| --- | --- |
| id | PK |
| name | 显示名 |
| path | 相对 `mount_root` 的 POSIX 路径；`.` 表示根目录 |
| is_active | 是否启用；服务层保证最多一个活动来源 |
| auto_rename / auto_organize | 默认关闭，仅在高置信度解析后触发 |
| confidence_threshold | 默认 0.75 |
| category_filters | JSON 数组（artifact category），为空表示全部类别 |
| **z_imported_at** | 一次性 `import_library` 完成标记 |
| last_scan_at / created_at / updated_at | |

#### files

| 字段 | 说明 |
| --- | --- |
| id | PK |
| path | 相对 `mount_root` 的唯一 POSIX 路径 |
| original_name | 首次发现时文件名 |
| ext / size / mtime | |
| sha256 | 可空；大文件延迟计算 |
| mime | |
| **source_id** | FK，首次发现来源，可空 |
| parse_status | `pending/parsed/failed/skipped` |
| parse_error | |
| metadata | 解析器**摘要** JSON（完整结果在 `/data/meta/{id}.json`） |
| **dedup_state** | `none / duplicate / keep / moved`（见 §4.4） |
| parsed_at / missing_at / created_at / updated_at | |
| duplicate_of_id | 内容重复时指向首个文件（可选） |

唯一约束：`path`；索引：`sha256`、`size`、`missing_at`、`(dedup_state, duplicate_of_id)`。

#### apps

| 字段 | 说明 |
| --- | --- |
| id | PK |
| name | 应用名 |
| sort_name | 排序名（去冠词/小写） |
| **sort_pinyin** | 中文排序键（可空，v1 可选填充） |
| developer | 开发商 |
| **app_group** | 业务分组（如“开发工具”），用于目录模板，可空；**v0.2 由 `category` 更名** |
| description | |
| icon_path | 相对 `/data/icons` |
| latest_version_label | 冗余展示字段 |
| **artifact_count / total_size** | 冗余聚合，产物写操作时增量维护 |
| **template_version** | 最近一次套用的命名/目录模板版本号 |
| **target_dir** | 整理目标目录缓存（相对 `mount_root`），保证多次整理目录名稳定 |
| merged_into_id | 合并预留 |
| created_at / updated_at | |

索引：`name`、`developer`、`sort_name`、`app_group`。

> 命名消歧：`apps.app_group` = 业务分组；`artifacts.category` = 产物类别。API 参数分别为 `app_group`、`artifact_category`，不再共用 `category`。

#### versions

| 字段 | 说明 |
| --- | --- |
| id | PK |
| app_id | FK |
| label | `1.2.3` / `2024` / `未知` |
| sort_key | 归一化排序串（算法见下） |
| channel | `stable/beta/other` |
| is_latest | bool |
| release_date | 可空 |

唯一：(app_id, label)。

**`sort_key` 算法（v0.2 明确定义）**：

1. 按 `[.\-_ +]` 切段，段数上限 6；
2. 纯数字段 → 左补零到 8 位，前缀 `n`；
3. 非数字段 → 小写后前缀 `s`，字母序比较；
4. 段不足补 `n00000000`；
5. 无法解析（`未知`）→ `zzzzzzzz`（排最后）；
6. 预发布后缀进 `channel`，不参与主体比较。

示例：`1.10` → `n00000001n00000010…`，`1.9` → `n00000001n00000009…`，因此 `1.10 > 1.9`。

`is_latest` 在“版本新增/删除/编辑”的同一事务内重算（取该 App 下 `channel != 'beta'` 且 `sort_key` 最大者；无 stable 时退化为最大者），并同步 `apps.latest_version_label`。

#### artifacts（操作单元）

| 字段 | 说明 |
| --- | --- |
| id | PK |
| app_id / version_id | FK，version 可空 |
| file_id | FK，可空（纯外链时为 null） |
| entry_type | `file` / `link` |
| category | `official_installer/official_portable/third_party_portable/cracked/plugin/skin/auxiliary/other` |
| platform | `windows/macos/linux/android/ios/universal`，可空 |
| arch | `x64/x86/arm64/armv7/universal`，可空 |
| item_name | 插件/皮肤/辅助的名称 |
| credit / origin / variant | 破解来源、发布渠道、变体标记 |
| version_label | 冗余（version 可空时展示） |
| note | 备注 |
| source_url | 外链或官方下载地址 |
| **metadata** | JSON：`compatible_versions`、`compatible_platforms`、`compatible_arch`、`watch_id` 等 |
| confidence | 0~1 |
| recognized_by | `auto/manual/ai` |
| status | `active/missing/trashed` |
| naming_dirty | 元数据修改或模板变更后置 true |
| from_inbox | 是否来自收件箱 |
| source_id | 产生产物的事件来源，可空 |
| display_name | **派生自 `files.path` 的 basename**，不可独立编辑 |
| created_at / updated_at | |

索引：`app_id`、`category`、`platform`、`status`、`file_id`。同一 `file_id` 只允许一个活动 artifact（`status='active'` 上的部分唯一约束）。

#### tags / app_tags

`tags(id, name unique, color)`；`app_tags(app_id, tag_id)` 联合主键。

#### app_visibility

`(app_id, user_id)` 联合主键，`hidden bool`。默认无记录即可见；后端列表/详情统一过滤。管理员不受限制。

#### jobs

| 字段 | 说明 |
| --- | --- |
| id | PK |
| type | `scan_source/scan_inbox/reconcile_library/import_library/parse_file/rename_artifact/organize_artifact/check_link/purge_trash/dedup_cleanup/ai_recognize` |
| status | `pending/running/success/failed/canceled` |
| priority | 越小越先 |
| payload / result | JSON |
| progress / total | int |
| error | text |
| attempts / max_attempts | 默认 3 |
| **available_at** | datetime null，最早可执行时间（退避）；null=立即 |
| **lease_until** | datetime null，running 租约截止；启动时据此回收僵尸任务 |
| **claimed_by** | str null，`hostname:pid:thread`，便于排查 |
| created_by | 可空 |
| created_at / started_at / finished_at | |

索引：`(status, available_at, priority, created_at)`；部分索引 `status='running'`（用于租约回收）。

#### operations（操作审计 / 收尾依据）

`id, job_id, actor_id, action, target_type, target_id, before JSON, after JSON, status, message, created_at, finished_at`。

- `action`：`move / rename / trash / restore / purge / mkdir`
- `status`：`started / done / failed / compensated`
- 文件操作**先写 `started` 并提交**，磁盘动作完成后再提交 `done`；异常路径由 `reconcile` 收敛（§7.4）。

#### share_links / share_tickets / share_downloads

- `share_links`：`id, token unique, artifact_id, password_hash, expires_at, max_downloads, download_count, created_by, created_at, revoked_at`
- `share_tickets`（v0.2 新增）：`id, jti unique, share_id, expires_at, session_key, created_at` —— 解锁后签发，短 JWT 的 `jti` 落库，便于吊销与计数
- `share_downloads`（v0.2 新增）：`id, share_id, ticket_id, started_at`，唯一约束 `(ticket_id, share_id)` —— 一个 ticket 只计一次

计数语义：`download_count = count(share_downloads where share_id=?)`，上限校验在**解锁与开始下载**两处，且首次 `200/206` 响应时插入记录（`INSERT OR IGNORE`）。

#### link_watches / link_watch_events

`link_watches`：`id, app_id, name, url, mode(direct|json), json_path_version, json_path_url, headers, interval_minutes, enabled, last_checked_at, last_etag, last_modified, last_version, created_at, updated_at`。

`link_watch_events`：`id, watch_id, version, download_url, file_id, status, message, created_at`。

#### upload_sessions / upload_chunks

- `upload_sessions`：`id, upload_id unique, user_id, file_name, size, chunk_size, total_chunks, status(uploading/assembling/done/failed), created_at, updated_at, expires_at`
- **`upload_chunks`**（v0.2 新增）：`(upload_id, idx)` 联合主键，`size int`，`sha256 str`，`created_at`

> 取代原 `received_chunks JSON`：避免每片 PUT 时整体重写，并让分片完整性可校验。

---

## 4. 文件生命周期

### 4.1 状态流转

```
发现文件 → File(pending) → 解析 → File(parsed) ─┬→ 识别/匹配 App → Artifact(active)
                                              └→ 低置信度 → 待人工确认（Artifact 创建但 confidence 低）
Artifact → 重命名 → naming_dirty=false
Artifact → 整理 → 两阶段移动 + DB path 更新
Artifact → 删除 → 硬链接入回收站 + status=trashed
文件丢失 → 扫描对账 → status=missing
File(duplicate) → 去重处置 → keep / moves 到 .appmanager/dupes/
```

### 4.2 扫描流程

1. 任务 `scan_source(source_id)` 或 `scan_inbox` 入队。
2. 遍历目录（`os.scandir` 递归），跳过：
   - `.appmanager/`、隐藏目录、符号链接（默认不跟随，记录警告）；
   - 当扫描 `source_root` 且受管目录位于其内部时，跳过 `inbox/`、`Z/`；
   - 不在支持扩展名集合中的文件。
3. 以相对路径查 `files`；若 `size + mtime` 未变化且 `parse_status=parsed`，跳过。
4. 需要解析时：
   - 文件小于阈值（默认 64 MB）或来自 inbox：同步计算 SHA-256；
   - 大文件默认只做浅解析（文件名/扩展名/顶层目录），深度解析由人工或后台任务触发。
5. 解析（**在子进程内**，见 §5.5）返回 `ParseResult`；摘要写 `File.metadata`，完整结果写 `/data/meta/{file_id}.json`。
6. **去重判定（v0.2 明确）**：仅当 `sha256` 非空且已存在带活动 artifact 的文件时：
   - 设 `dup.dedup_state='duplicate'`、`dup.duplicate_of_id=首个文件.id`；
   - 不创建 Artifact；
   - 不删除、不移动文件（处置权交给用户，见 §4.4）。
7. 匹配 App：
   - 精确名/别名匹配；
   - 大小写、空格、版本号归一化后匹配；
   - 开发者匹配；
   - 仍失败则创建新 App（名称来自解析结果，缺失时用文件名清洗结果）。
   - 低置信度不自动创建？v1 骨架默认创建但标记低置信度，管理员可合并/改名。设计目标允许“先入库再整理”。
8. 创建 Version（若版本可识别）、Artifact，更新 `apps.artifact_count/total_size`。
9. 若来源开启 `auto_rename` 且置信度 ≥ 阈值、类别在过滤范围内：入队 `rename_artifact`。
10. 若来源开启 `auto_organize`：入队 `organize_artifact`（内部包含重命名）。

### 4.3 Z 目录对账与一次性导入

`reconcile_library` 任务只做：

- 已知 `files.path` 不存在 → 标记 `missing`；
- 在 Z 中发现未知文件 → 记录候选（不自动建 artifact），避免与已有条目重复；
- 修复 `files.path` 大小写/路径漂移（可选）；
- **收尾未完成的 `operations(status='started')`**（§7.4）；
- **回收僵尸任务**（`status='running'` 且租约过期）。

`import_library`（v0.2 新增，一次性）：

1. 仅管理员可触发，仅在 `sources.z_imported_at IS NULL` 时允许；
2. 递归扫描 `Z/`，按 §4.2 流程建库（此时 Z 作为导入源，排除 `.appmanager/`）；
3. 完成后 `sources.z_imported_at=now`；
4. UI 在首次向导中作为可选步骤：“我已有一个整理好的软件库，直接从 Z 导入”。

### 4.4 去重规则与处置

- 文件级：`sha256` 相同视为同一内容；`duplicate_of_id` 指向首个文件。
- 产物级：同一 `file_id` 只能有一个活动 artifact。
- App 级：自动匹配失败时优先提示人工合并，不在扫描中静默合并；合并预留 `merged_into_id`。
- **重复文件处置（v0.2 新增）**：`GET /api/files/duplicates` 按 `duplicate_of_id` 分组返回，提供三种动作：
  - `keep`：标记 `dedup_state='keep'`，不再重复提示；
  - `quarantine`：原子移动到 `.appmanager/dupes/{file_id}-{name}`，标 `moved`，可由回收站页面统一清理；
  - `purge`：移入回收站（等价删除），保留 30 天。
  与 §6.3 第 7 步“同名同哈希直接清理”联动，但**默认关闭**，且必须经过回收站。

---

## 5. 解析器

### 5.1 接口

```python
@dataclass
class ParseResult:
    product_name: str | None
    company: str | None
    version: str | None
    description: str | None
    platform: str | None
    arch: str | None
    icon_bytes: bytes | None
    icon_ext: str = "ico"
    confidence: float = 0.0
    category_hint: str | None = None
    extra: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
```

注册表按扩展名选择解析器，链式回退：具体解析器 → 通用归档解析器 → 文件名解析器。任何异常不得中断扫描，只写 `parse_error`。

### 5.2 v1 解析能力

| 类型 | 方式 | 说明 |
| --- | --- | --- |
| `.exe` | pefile 读取 VERSIONINFO（ProductName/CompanyName/FileVersion）、RT_GROUP_ICON 提取图标 | 无 pefile 时回退文件名 |
| `.msi` | `msiinfo export` 读取 Property 表，提取 Icon 流 | 需要 msitools；失败回退文件名 |
| `.zip` / `.7z` | **`7zz l -slt` 列目录**；需要 `appinfo.ini`、`readme*` 时用 `7zz x -so <entry>` 单流提取（≤8 MB） | 不解压到磁盘 |
| `.apk` / `.apks` | androguard（可选依赖） | 未安装时回退文件名；`.apks` 视为 bundle |
| `.iso` | `7zz l` 查看卷标与顶层 setup 文件 | 默认浅解析，超大 ISO 不展开 |
| `.dmg` | `7zz l` / 卷标，`icon.icns` | 需要 7zz 支持 dmg；失败回退文件名 |
| `.pkg` | `xar`/`PackageInfo`；不可用时 7zz 列表 | 回退文件名 |
| `.rar` | 7zz 若支持则列出，v1 不保证 | 设计预留 |
| 其他 | 文件名解析 | 版本号、平台、架构、类别关键词 |

文件名解析规则：

- 版本：`v?1.2.3`、`1.2.3.4567`、`20xx`、`Build 1234`；
- 平台：`win/win32/win64/windows`、`mac/osx/dmg`、`linux`、`android/apk`、`ios`；
- 架构：`x64/x86_64/amd64`、`x86/32bit`、`arm64/aarch64`、`armv7`；
- 类别关键词：`portable/绿色`、`crack/破解/patch/keygen`、`plugin/插件/addon`、`skin/皮肤/theme`、`汉化`；
- 清理：去掉扩展名、版本号后再作为 App 候选名。

### 5.3 图标

- 提取后统一存 `/data/icons/{app_id}/{hash}.{ext}`，App 记录相对路径。
- exe 的 ico 直接保存；如需 PNG，后台用 Pillow 转换（可选依赖），转换在子进程内完成。
- 图标输入做上限校验（≤2 MB，边长 ≤2048），超出直接放弃并记 `warnings`。
- AI 视觉识别时读取图标并 base64 内联。

### 5.4 大文件策略

- 默认 `APP_SYNC_HASH_LIMIT_MB=64`，超过则只计算大小/修改时间，SHA-256 由后台任务按需计算。
- ISO/大型套件默认浅解析，不展开内部目录，避免扫描阻塞。
- 所有解析在 worker 内**串行提交到子进程**执行（§5.5），磁盘 IO 友好。

### 5.5 解析隔离与限额（v0.2 新增，P0-5）

**原则：解析对象是不可信输入，必须在独立进程内完成，主进程只接收结构化结果。**

1. **子进程执行**：

   ```python
   proc = subprocess.run(
       [sys.executable, "-m", "app.parsers.child", "--kind", ext],
       input=path.encode(), capture_output=True,
       timeout=settings.parse_timeout,          # 默认 120s
       env=sanitized_env,
   )
   # 退出码：0=成功；2=不支持；3=超时由 timeout 抛出；其余=失败
   ```

2. **资源上限**（子进程内首行设置）：

   ```python
   resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30))   # 1 GiB
   resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
   resource.setrlimit(resource.RLIMIT_FSIZE, (8 << 20, 8 << 20)) # 写出上限
   ```

3. **归档只列目录**：只用 `7zz l -slt`，禁止 `x` 到磁盘；确需读内嵌小文件时 `7zz x -so` 单流，限 8 MB、限 1 个 entry。
4. **输出上限**：stdout JSON ≤ 256 KB，超出视为恶意并标记 `parse_error=output_too_large`。
5. **超时与崩溃分类**：`TimeoutExpired` → `failed/timeout`；非 0 退出 → `failed/exit_{code}`；`OSError`（信号）→ `failed/crashed`。**主进程永不因解析失败而退出**。
6. **大文件短路**：`size > 512 MB` 或 `size > 阈值 且 扩展名 ∈ {iso,dmg,pkg,apks}` → 直接 shallow，不进子进程。

验收用例：10 MB 的 zip 炸弹、截断的 PE、含 100 万条目的 7z 列表、`/dev/zero` 伪文件。要求扫描在时限内完成、内存平稳、任务记为 failed 而非挂死。

---

## 6. 命名与整理

### 6.1 占位符

| 占位符 | 来源 |
| --- | --- |
| `{app}` | App.name |
| `{developer}` | App.developer |
| `{app_group}` | App.app_group（v0.2 由 `{app_category}` 更名） |
| `{version}` | Version.label / artifact.version_label |
| `{platform}` | artifact.platform |
| `{arch}` | artifact.arch |
| `{item}` | artifact.item_name |
| `{category}` | artifact.category（产物类别） |
| `{credit}` | artifact.credit |
| `{origin}` | artifact.origin |
| `{variant}` | artifact.variant |
| `{note}` | artifact.note |
| **`{ext}`** | 扩展名，**不含点**（`exe`） |
| **`{ext_dot}`** | 扩展名，**含点**（`.exe`） |
| `{year}` | 文件修改年份（按 `APP_TZ`，默认 `Asia/Shanghai`） |

规则：

- 空值占位符输出空串，连续分隔符折叠，首尾分隔符去除；
- 文件名清洗非法字符 `<>:"/\|?*` 与控制字符，去除结尾点/空格，避开 Windows 保留名（CON、PRN、AUX 等）；
- 单段长度 ≤ 120 字符，总路径 ≤ 240 字符，超长截断并追加短哈希；
- **扩展名规则（v0.2 消歧）**：模板中若既无 `{ext}` 也无 `{ext_dot}`，自动追加 `{ext_dot}`；已有任一则不再追加。默认模板统一写 `{ext_dot}`，避免 `xxx.exe.exe`。
- 重命名后若目标已存在，追加 ` (2)`、` (3)`，或按策略失败（默认追加序号，判定对象是**完整目标路径**而非文件名）；
- 元数据修改将 `naming_dirty=true`，仅提示“建议重命名”，不自动执行，除非来源开启自动整理；
- 全局模板变更时，把 `template_version` 更新，并批量标记受影响的 `naming_dirty=true`，UI 提供“按新模板预览 → 选中执行”。

默认文件名模板（可在设置中覆盖）：

| 类别 | 模板 |
| --- | --- |
| official_installer | `{app}_{version}_{platform}_{arch}{ext_dot}` |
| official_portable | `{app}_{version}_{platform}_Portable{ext_dot}` |
| third_party_portable | `{app}_{version}_{platform}_{origin}_绿色版{ext_dot}` |
| cracked | `{app}_{version}_{platform}_{credit}_{variant}{ext_dot}` |
| plugin | `{app}_{item}_{version}{ext_dot}` |
| skin | `{app}_{item}{ext_dot}` |
| auxiliary | `{app}_{item}{ext_dot}` |
| other | `{app}_{version}{ext_dot}` |

### 6.2 目录模板

默认 App 根：`Z/{app_group?}/{app}`（`app_group` 为空则省略）。

**同名 App 的去重后缀（v0.2 修订，P1-10）**：不再使用内部 `app_id`，改为

1. 若 `developer` 非空 → `{app} - {developer[:12]}`；
2. 仍冲突 → `{app} - {developer[:12]} (2)`、`(3)`…；
3. 判定依据是“已存在的目录名 + 数据库内该 app 的目标路径”，并落库到 `apps` 的 `target_dir` 缓存，保证多次整理稳定不漂移。

| 类别 | 子路径 |
| --- | --- |
| official_installer | `安装包/{platform}/{version}/{arch}` |
| official_portable | `官方绿色/{platform}/{version}/{arch}` |
| third_party_portable | `第三方绿色/{platform}/{version}/{arch}` |
| cracked | `破解/{platform}/{version}` |
| plugin | `插件/{item}/{version}` |
| skin | `皮肤/{item}` |
| auxiliary | `辅助/{item}` |
| other | `其他` |

空段省略。插件/皮肤/辅助天然跨版本、跨平台，因此不强制出现 `{version}`；兼容性写入 `Artifact.metadata`（`compatible_versions`、`compatible_platforms`、`compatible_arch`），而不是制造更深目录。

第三方/破解“同版本多来源”不为每个来源建目录，而是将 `{credit}`、`{variant}` 写入文件名。

### 6.3 整理事务（两阶段，v0.2 重写，P0-4）

`organize_artifact` / `rename_artifact` / 回收站移动共用同一套“两阶段”流程。**不再依赖运行时回滚，而是保证任何中断点都可收敛。**

**阶段 1：记账并提交**

```
BEGIN; INSERT operations(action, target_type, target_id, before, after,
       status='started', job_id, actor_id); COMMIT;
```

**阶段 2：执行磁盘操作**

1. 若目标目录不存在则创建（也记一条 `mkdir`，便于补偿时删空目录）。
2. 同卷：`os.replace(src, dst)`（rename）或 `os.link + os.unlink`（入回收站）。
3. 跨卷：`shutil.copyfileobj` 边复制边算源/目标 SHA-256（**强制**，即使超过 `SYNC_HASH_LIMIT`），结束后比对 size + hash，再删除源。哈希不一致 → 删目标、操作失败。
4. 校验：目标 `stat().st_size == 源 size`；同卷 rename 视为原子，可不重算哈希。

**阶段 3：落库并提交**

```
BEGIN;
  UPDATE operations SET status='done', finished_at=now WHERE id=:op;
  UPDATE files SET path=:new_path, updated_at=now WHERE id=:file;
  UPDATE artifacts SET display_name=:basename, naming_dirty=false,
         metadata=... WHERE id=:artifact;
COMMIT;
```

**失败与中断的收敛（§7.4）**

| 中断点 | 磁盘 | DB | 收敛动作 |
| --- | --- | --- | --- |
| 阶段 1 未提交 | 无变化 | 无记录 | 无（任务重试即可） |
| 阶段 1 已提交 | 可能部分创建目录 | `started` | 目标存在 → 补完阶段 3；目标不存在 → 删空目录并标 `compensated` |
| 阶段 3 未提交 | 已移动 | `started` | 目标存在且源不存在 → 补完 DB；源仍存在 → 重试 move |
| 阶段 3 已提交 | 已移动 | `done` | 无 |

其它规则：

- 目标冲突：默认追加序号；若同名同哈希，**默认不清理**，只标记为重复并提示（清理动作见 §4.4，需显式配置）。
- 完成后清理空的 inbox 子目录（不删除 inbox 本身）。
- `display_name` 不单独维护，始终由 `files.path` 派生。

---

## 7. 任务系统

### 7.1 队列与认领（v0.2 重写，P0-2）

- 使用数据库表 `jobs`，worker 线程循环认领。
- 生产环境（SQLite）worker 与 API 同进程，单线程执行；也支持 `python -m app.worker` 独立进程（需 PostgreSQL 或单实例）。**无论哪种形态，认领必须是原子的。**

**认领语句（乐观锁 + `rowcount` 判定）**

```sql
-- SQLite：外层用 BEGIN IMMEDIATE（写锁立刻获得，避免 SELECT/UPDATE 之间被插队）
UPDATE jobs
   SET status = 'running',
       started_at = :now,
       attempts = attempts + 1,
       claimed_by = :worker_id,
       lease_until = :lease_deadline
 WHERE id = (
        SELECT id FROM jobs
         WHERE status = 'pending'
           AND (available_at IS NULL OR available_at <= :now)
         ORDER BY priority, created_at
         LIMIT 1
       )
   AND status = 'pending';
-- rowcount = 1 → 认领成功，再 SELECT 读回整行；0 → 空队列或竞争失败，退避后重试
```

PostgreSQL 分支：`SELECT ... FOR UPDATE SKIP LOCKED` 后再 `UPDATE`，或直接用同一条 `UPDATE ... WHERE id = (SELECT ... FOR UPDATE SKIP LOCKED)`。

**租约与心跳**

- `lease_until = now + APP_JOB_LEASE_SECONDS`（默认 300s）；
- 长任务每 `lease/3` 秒续约（`UPDATE jobs SET lease_until=... WHERE id=:id AND claimed_by=:me`）；
- 续约失败（`rowcount=0`）说明任务已被回收，任务应立即中止并放弃写库。

**启动回收**：应用/worker 启动时执行

```sql
UPDATE jobs SET status='pending', available_at=:now, claimed_by=NULL, lease_until=NULL,
       error=COALESCE(error,'') || '[requeued after crash]'
 WHERE status='running' AND (lease_until IS NULL OR lease_until < :now);
```

**失败重试**：`attempts < max_attempts` 时置回 `pending`，`available_at = now + backoff(attempts)`（`30s * 2^(n-1)`，上限 10 分钟）；否则 `failed`。

**任务类型注册**到 handler map；未知类型直接 `failed`。

### 7.2 调度

APScheduler（BackgroundScheduler）在应用启动时注册：

- 每 N 分钟：为活动来源与 inbox 入队扫描（默认 30 分钟，可配置）；
- 每 1 分钟：检查到期的链接监控，入队 `check_link`；同时入队 `reconcile_library`（轻量，仅收尾未完成 operations）；
- 每天：`purge_trash`（按保留天数）、`dedup_cleanup`（可选）。

`APP_WORKER_ENABLED=false` 可关闭 worker 与调度（用于迁移/只读实例）。

### 7.3 进度与取消

- handler 可通过 `JobContext` 更新 `progress/total`；
- 取消：API 将 `status=pending` 的任务置为 `canceled`；运行中任务置 `cancel_requested`（复用 `payload` 或独立 bool 列），handler 协作式检查 `ctx.canceled`，在安全点退出并标记 `canceled`；
- 运行中取消需保证不打断阶段 3 的 DB 事务，只在阶段边界生效。

### 7.4 一致性收尾（reconcile，v0.2 新增）

`reconcile` 是**唯一**负责“磁盘与 DB 对齐”的组件，被三处调用：`reconcile_library` 任务、应用启动、`storage/status` 自检（只读模式）。

职责：

1. 遍历 `operations(status='started')` 且 `created_at < now-5min`（避免打断正在执行的任务），按 §6.3 表格收敛；
2. 收敛失败超过 2 次 → `status='failed'` 并在任务中心暴露“需人工确认”；
3. 对 `files.path` 做存在性巡检（限最近 N 条 + 全量低频），缺失则 `missing`；
4. 发现“磁盘有、DB 无”的文件（限 `Z/` 顶层与 `inbox/`），只记录候选，不自动建库。

---

## 8. API 设计

统一前缀 `/api`，JSON，错误格式：

```json
{"detail": "错误信息", "code": "optional_code"}
```

分页参数：`page`（从 1 开始）、`page_size`（默认 50，最大 200）；响应 `{items, total, page, page_size}`。

**错误码表（v0.2 新增）**：`auth_failed`、`forbidden`、`not_found`、`validation_error`、`source_path_invalid`、`path_escape`、`job_conflict`、`upload_incomplete`、`upload_chunk_hash_mismatch`、`share_expired`、`share_limit_reached`、`ai_unreachable`、`ai_target_blocked`、`migration_failed`、`storage_readonly`。

### 8.1 认证与初始化

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/setup/status` | 是否已初始化、挂载路径、目录布局、同步范围、迁移版本、迁移备份是否可用 |
| POST | `/setup` | 创建管理员、写入初始设置；仅当用户数为 0 |
| POST | `/auth/login` | 用户名/密码，写入 HttpOnly Cookie，同时返回 token |
| POST | `/auth/logout` | 清除 Cookie |
| GET | `/auth/me` | 当前用户与权限 |
| POST | `/auth/password` | 修改自己的密码（同时 `token_version + 1`，其他会话失效） |

### 8.2 应用与产物

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/apps` | `q, app_group, artifact_category, platform, tag, source, status, sort, page, page_size` |
| GET | `/apps/{id}` | 详情：版本、产物、标签、可见性 |
| PATCH | `/apps/{id}` | 名称/开发者/分组/描述/标签（改分组会标 `naming_dirty`） |
| POST | `/apps/{id}/merge` | 合并到目标 App（预留） |
| GET | `/apps/{id}/visibility` | 管理员查看隐藏用户 |
| PUT | `/apps/{id}/visibility/{user_id}` | 设置隐藏 |
| GET | `/artifacts/{id}` | 产物详情 |
| **POST** | `/artifacts` | **新建纯外链产物**（`entry_type=link`，`app_id`+`source_url`） |
| PATCH | `/artifacts/{id}` | 元数据修改，置 `naming_dirty` |
| POST | `/artifacts/{id}/rename` | 按模板原地重命名（任务） |
| POST | `/artifacts/{id}/organize` | 重命名并移动到 Z（任务） |
| POST | `/artifacts/{id}/naming-preview` | 预览文件名/目标目录（幂等只读） |
| POST | `/artifacts/{id}/ai-recognize` | 调用 AI 补全元数据（可选图标），返回建议不落库 |
| DELETE | `/artifacts/{id}` | 移动到回收站 |
| GET | `/artifacts/{id}/download` | 文件下载，支持 Range |
| GET | `/apps/{id}/icon` | App 图标 |
| POST | `/apps/batch` | 批量重命名/整理/删除/打标签 → 返回 `job_id`（超过 20 条即任务化） |
| GET | `/files/duplicates` | 重复文件分组列表 |
| POST | `/files/{id}/dedup` | `{action: keep|quarantine|purge}` |

### 8.3 上传

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/uploads` | `{file_name,size,chunk_size}` → `{upload_id, received_chunks: [idx, ...]}`（由 `upload_chunks` 聚合，只读视图） |
| GET | `/uploads/{upload_id}` | 断点续传状态 |
| PUT | `/uploads/{upload_id}/chunks/{index}` | 原始二进制分片，头 `X-Chunk-Sha256` 必填 |
| POST | `/uploads/{upload_id}/complete` | 校验全部分片 + 合并到 `inbox/`，入队扫描 |
| DELETE | `/uploads/{upload_id}` | 取消并清理临时分片 |

分片存 `/data/tmp/uploads/{upload_id}/`；响应的 `received_chunks` 是 `upload_chunks` 表 `select idx` 的聚合视图，不再整列重写。

`complete` 校验项：`count(upload_chunks) == total_chunks` → 每片 `sha256` 与落盘文件一致 → 合并后总 `size` 一致 → 整体哈希（可选）→ 移入 `inbox/`。

### 8.4 来源、任务、设置

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/sources` | 来源列表、同步范围、最近扫描、`z_imported_at` |
| POST | `/sources` | 新增来源（**校验路径合法性**，见 §2.1） |
| PATCH | `/sources/{id}` | 启用、自动改名/整理、阈值、类别过滤 |
| DELETE | `/sources/{id}` | 删除配置（不删文件） |
| POST | `/sources/import-library` | 一次性从 `Z/` 导入（仅管理员、仅一次） |
| GET | `/storage/status` | 挂载可读写、磁盘空间、受管目录、同步范围、迁移状态 |
| POST | `/scan` | `{target: source|inbox|library|source_id}` 入队 |
| GET | `/jobs` | 状态过滤、分页 |
| GET | `/jobs/{id}` | 详情、result、error、`claimed_by` |
| GET | `/jobs/stream` | SSE：任务状态变更推送 |
| POST | `/jobs/{id}/cancel` | 取消 |
| GET | `/settings` | 分组返回（敏感字段掩码） |
| PUT | `/settings` | 更新；AI Key 加密；模板变更时批量标 `naming_dirty` |
| POST | `/ai/test` | 测试 AI 连接（目标地址同样过守卫） |
| GET | `/meta/options` | 枚举、模板占位符、默认模板、错误码 |
| GET | `/system/backup` | 下载备份 zip（sqlite online backup + settings + icons 清单） |

### 8.5 用户、分享、回收站、监控

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/users` | 管理员列表/创建（`manage_users` 不可授予 `admin`） |
| PATCH/DELETE | `/users/{id}` | 修改角色/权限/密码/禁用；**DELETE 即软删除**；不能删除最后一个管理员 |
| GET/POST | `/shares` | 我的分享/创建 |
| DELETE | `/shares/{id}` | 撤销 |
| GET | `/public/shares/{token}` | 公开信息（是否需要口令、过期、剩余次数） |
| POST | `/public/shares/{token}/unlock` | 校验口令 → `Set-Cookie: appm_ticket=...`（HttpOnly，10 分钟）+ 返回剩余次数 |
| GET | `/public/shares/{token}/download` | 依赖 ticket Cookie，支持 Range；首次响应计数 |
| GET | `/tags` / POST | 标签列表/创建 |
| PATCH/DELETE | `/tags/{id}` | 改名/改色/删除（删除同时清理 `app_tags`） |
| GET | `/trash` | 回收站条目（`artifact` 维度） |
| POST | `/trash/{artifact_id}/restore` | 恢复 |
| DELETE | `/trash/{artifact_id}` | 彻底删除（仅 admin，二次确认） |
| GET/POST | `/links` | 监控列表/创建 |
| PATCH/DELETE | `/links/{id}` | 修改/删除 |
| POST | `/links/{id}/check` | 立即检查 |

### 8.6 权限与可见性

- 认证：JWT HS256，默认 7 天，payload 含 `sub`、`role`、`ver`；Cookie `appm_session`（HttpOnly、SameSite=Lax、Secure 由环境控制）。
- **每次鉴权**：读用户行 → 校验 `is_active`、`deleted_at is null`、`token_version == ver`；不等则 401（P1-1）。
- 写操作同时接受 Bearer token（便于脚本）。
- 权限依赖：`require_perm("organize")`；管理员跳过。
- App 查询统一附加 `NOT EXISTS(hidden=1 AND user_id=当前用户)`；详情/下载/分享创建同样校验，**越权统一返回 404**（P1-11）。
- 管理员可看全部；隐藏仅对普通用户生效。

### 8.7 接口级权限矩阵（v0.2 新增，P1-6）

| 接口 | admin | 普通用户所需权限 |
| --- | --- | --- |
| GET `/apps`、`/apps/{id}`、`/artifacts/{id}`、下载、图标 | ✓ | 登录即可（受可见性过滤） |
| PATCH `/apps/{id}`、`/artifacts/{id}` | ✓ | `edit` |
| POST `/artifacts/{id}/rename` | ✓ | `rename`（`organize` 亦可） |
| POST `/artifacts/{id}/organize` | ✓ | `organize` |
| POST `/artifacts`（纯外链） | ✓ | `edit` |
| DELETE `/artifacts/{id}` | ✓ | `delete` |
| POST `/apps/batch` | ✓ | 按子动作逐项校验 |
| POST `/uploads/**` | ✓ | `upload` |
| GET/POST `/shares` | ✓ | `manage_links`，且仅能分享自己有权限看到的产物 |
| GET `/public/**` | 匿名 | 无需登录 |
| GET/POST/PATCH/DELETE `/users` | ✓ | `manage_users`（**不可授予 admin 角色、不可改自己的 role**） |
| GET/PUT `/settings` | ✓ | `manage_settings`（GET 普通用户仅返回非敏感分组） |
| POST `/scan`、`/sources/**` | ✓ | `organize` 或 `manage_settings` |
| POST `/sources/import-library` | ✓ | 仅 admin |
| GET `/jobs`、`/jobs/{id}` | ✓ | 仅自己创建的任务 |
| POST `/jobs/{id}/cancel` | ✓ | 自己创建的任务 |
| GET `/trash`、restore | ✓ | `delete` |
| DELETE `/trash/{id}`（彻底删） | ✓ | 仅 admin（二次确认） |
| GET/POST/PATCH/DELETE `/links` | ✓ | `manage_links` |
| GET `/system/backup` | ✓ | 仅 admin |

### 8.8 批量、流式与契约

- 批量接口返回 `{job_id}`，前端跳任务中心；≤20 条的“打标签”可同步完成。
- `GET /jobs/stream` 用 SSE 推送 `{job_id,status,progress}`，前端替代轮询。
- 构建期用 `openapi-typescript` 从 `/openapi.json` 生成前端类型，禁止手写重复 DTO。

---

## 9. 前端设计

### 9.1 路由（v0.2 补齐，P2-24）

```
/setup            初始化向导（无用户时）
/login            登录
/                 资源库（默认）
/apps/:id         应用详情
/trash            回收站
/shares           我的分享
/jobs             任务中心
/settings         设置（标签页：存储与来源 / 命名与整理 / AI / 用户 / 链接监控 / 系统）
/share/:token     公开分享页（无需登录）
```

未登录访问受保护路由跳转 `/login`；未初始化跳转 `/setup`；数据库迁移未完成时进入 `/setup?state=migrating`（只读提示 + 自动重试）。

### 9.2 视觉

- shadcn/ui 风格：CSS 变量 + Tailwind，浅色/深色，多主题预设（zinc、slate、green、violet、rose、amber）。
- 主题切换器固定在右上角，同时在左下角提供快捷入口；选择持久化到 localStorage。
- 密集列表：行高 44–52px，表头吸顶，分页；卡片视图用于大屏。
- 所有弹窗使用 shadcn Dialog（Radix），不使用 `alert/confirm/prompt`。
- 加载骨架、空状态、错误重试；避免布局抖动（固定工具栏高度、表格列宽）。
- 中文界面；时间、大小、平台、类别有统一格式化与 tooltip。

### 9.3 页面要点

**资源库**

- 顶部：搜索框、业务分组/产物类别/平台/来源/标签筛选、排序、视图切换、批量模式。
- 列表列：图标、名称、开发者、最新版本、类别、平台、大小、修改时间、状态标记（缺失/低置信度/待整理）。
- 批量操作：重命名、整理、删除、打标签（>20 条转任务）。
- 右侧详情抽屉或跳转详情页；显示“inbox/Z 是否在同步范围”提示。
- 顶部入口“重复文件 (N)”→ 去重页面。

**应用详情**

- 头部：图标、名称、开发者、分组、标签、可见性。
- 版本分组视图 / 平台分组视图切换。
- 产物行：类别、平台、架构、版本、来源/破解者、备注、文件大小、路径、操作（重命名、整理、下载、分享、AI 识别、删除）。
- 元数据编辑 Dialog；修改后出现“建议重命名”提示；`naming-preview` 实时展示目标路径。

**设置**

- 存储与来源：挂载状态、目录布局、同步范围警告、来源选择（根目录/子目录）、自动扫描间隔、立即扫描、`Z/` 一次性导入。
- 命名与整理：文件名模板、目录模板、占位符说明（含 `{ext}` / `{ext_dot}` 区别）、实时预览、批量重命名入口。
- AI：协议（OpenAI/Anthropic）、Base URL（私网地址需显式开关）、模型、密钥、提示词、测试连接。
- 用户：列表、角色、细粒度权限、重置密码、禁用。
- 链接监控：列表、模式、间隔、立即检查、事件历史。
- 系统：回收站保留天数、分享默认值、任务并发、迁移版本与备份、日志级别（只读展示）。

**任务中心**：类型、状态、进度、耗时、错误、`claimed_by`；可取消 pending；SSE 实时更新。

**回收站**：文件、来源、删除时间、剩余保留天数；恢复 / 彻底删除（二次确认）；同步范围警告。

---

## 10. AI 识别

### 10.1 配置

存 `settings["ai"]`：

```json
{
  "enabled": false,
  "protocol": "openai",
  "base_url": "https://api.openai.com/v1",
  "model": "gpt-4o-mini",
  "api_key_enc": "fernet:...",
  "timeout": 60,
  "use_icon": true,
  "allow_private_network": false,
  "prompt": "你是软件安装包识别助手……只输出 JSON"
}
```

密钥使用 Fernet（密钥由 `APP_SECRET_KEY` 派生）加密。接口返回时掩码为 `sk-***abc`。

### 10.2 请求

- OpenAI 兼容：`POST {base_url}/chat/completions`，`Authorization: Bearer`，可选 `response_format={"type":"json_object"}`；视觉消息使用 `image_url` data URI。
- Anthropic 兼容：`POST {base_url}/v1/messages`，`x-api-key`、`anthropic-version: 2023-06-01`，图像使用 `source.type=base64`。
- 输出 JSON 字段：`app_name, developer, version, platform, arch, category, item_name, credit, origin, variant, note, confidence`。
- 服务端做白名单校验与置信度裁剪，AI 只作为“建议”，不直接覆盖人工字段；应用前需用户确认或显式自动模式。

### 10.3 失败处理

超时/非 2xx/JSON 解析失败均返回可读错误，任务记录错误，不回滚已有元数据。

### 10.4 目标地址守卫（v0.2 新增，P1-13）

`base_url` 由用户输入，必须在**每次调用前**校验：

1. 仅允许 `http/https`；
2. 解析主机名得到全部 IP（`getaddrinfo`），任一落入以下范围即拒绝：私有网段（`10/8`、`172.16/12`、`192.168/16`、`fc00::/7`）、回环、link-local（`169.254/16`、`fe80::/10`）、`0.0.0.0/8`、组播、`metadata` 常见地址；
3. `settings.ai.allow_private_network=true`（或 `APP_AI_ALLOW_PRIVATE=1`）时放行，但 UI 必须显示“该地址位于内网，可能访问到容器网络”的警示；
4. 禁用重定向跨域（`follow_redirects=False`），如需重定向则重新跑上述校验；
5. 每次调用把 `host` 记入 `operations`（`action='ai_call'`），便于审计。

---

## 11. 链接监控

v1 两种模式：

1. **direct**：对已知下载直链做条件 GET（`If-None-Match`/`If-Modified-Since`）。`200` 且内容为文件时下载到 `/data/tmp`，校验后移入 `inbox/`，触发扫描，创建 Artifact（默认 `official_installer` 或 `official_portable`，可配置）。`304` 视为无更新。
2. **json**：GET JSON，按点路径提取 `version` 与 `download_url`；版本变化时下载新包。支持自定义 headers（如 GitHub API）。

**首次检查语义（v0.2 明确）**：`last_etag` 为空时，`direct` 模式只记录 ETag/Last-Modified 与响应长度，**不下载**；若 `last_version` 为空，`json` 模式只记录当前版本。避免首次接入时把库里已有的大文件全部重下一遍。可在调用 `POST /links/{id}/check?force_download=true` 时强制。

限制：不解析 HTML；需要登录/验证码的站点不支持；下载大小上限 `APP_MAX_DOWNLOAD_MB`；同一 watch 串行检查；下载地址同样过 §10.4 的私网守卫（可关闭）。

每次检查写 `link_watch_events`，成功下载关联 `file_id`。原链接仍作为 Artifact 的 `source_url` 保留，`watch_id` 写入 `artifact.metadata`。

---

## 12. 上传、下载、分享、回收站

### 12.1 上传

- 前端计算 `chunk_size = 8 MiB`（可配置），并发 2–3 个分片，每片带 `X-Chunk-Sha256`。
- 服务端写入 `upload_chunks`，校验分片哈希；支持断点续传、重复分片覆盖（同 idx 同哈希幂等）。
- 完成后合并到 `/data/tmp/uploads/{upload_id}/assembled`，校验总大小与整体哈希后移动到 `inbox/{safe_name}`；同名冲突追加时间戳。
- 上传者需 `upload` 权限；上传完成后自动入队扫描（可配置）。
- 未完成的 session 超过 `APP_UPLOAD_TTL_HOURS`（默认 24）由定时任务清理。

### 12.2 下载

- 支持 `Range: bytes=start-end`，返回 `206`、`Content-Range`、`Accept-Ranges`。
- 打开文件用 `os.open(path, O_RDONLY | O_NOFOLLOW)`，`fstat` 后写头，避免 TOCTOU 与链接替换。
- 文件名使用 RFC 5987 `filename*`，兼容中文。
- 路径必须解析在 `mount_root` 内（§13-4），禁止 `..`、符号链接逃逸。

### 12.3 分享

- 创建：`artifact_id`、可选口令、过期时间、最大下载次数。
- 公开页只暴露必要信息；口令 bcrypt 存储。
- **解锁**：校验口令 → 创建 `share_tickets` 行 → 签发 10 分钟 JWT（`jti` 落库）→ `Set-Cookie: appm_ticket`（HttpOnly、`Path=/api/public/shares/{token}`、SameSite=Lax）。**ticket 不出现在 URL**（P1-7）。
- **下载计数**：首次 `200/206` 响应时 `INSERT OR IGNORE INTO share_downloads(ticket_id, share_id)`；`download_count` 由该表 `count(*)` 派生。Range 并发只算一次。
- **长下载**：ticket 有效期在首个响应后延长到“连接结束 + 30 分钟”，通过 `share_tickets.expires_at` 更新实现。
- 撤销立即生效（删除 tickets、`revoked_at` 置位）。

### 12.4 回收站（v0.2 改硬链接）

- 删除 Artifact（同卷）：`os.link(src, .appmanager/trash/{artifact_id}-{name})` 后 `os.unlink(src)`；两阶段记账（§6.3）。硬链接不复制数据、原 inode 保留，恢复只需反向 `link`。
- 跨卷（不应发生，兜底）：退化为 `shutil.move` + 哈希校验。
- 删除 Artifact 记录 `status='trashed'`，`files` 仍指向原路径（不存在）→ 由 `reconcile` 标记 `missing` 不误报。
- 恢复：按 operations 记录 `link` 回原路径；冲突则恢复到 `inbox/` 并提示。
- 彻底删除：删除硬链接与记录（`purge`，仅 admin，二次确认）。
- 保留天数默认 30，每日清理；清理即 `unlink` 硬链接，最后一个链接消失时数据才真正释放。
- UI 警告：当 `source_root == mount_root` 时，回收站位于同步范围，文件删除/恢复会同步到其他设备。

---

## 13. 安全

> 本节按条编号（1–13），正文中以 `§13-4` 指第 4 条。

1. 密码 bcrypt；登录失败不区分“用户不存在/密码错误”；记录失败次数（预留限速）。
2. JWT 密钥来自 `APP_SECRET_KEY`；生产必须设置，否则启动拒绝（开发模式除外）。
3. Cookie HttpOnly + SameSite=Lax；写操作要求 JSON Content-Type 或 Bearer，降低 CSRF 面。
4. **路径校验（v0.2 重写，P0-3）**：单一入口 `storage.resolve(rel)`：

   ```python
   ROOT = Path(os.path.realpath(settings.mount_root))       # 根先归一化
   def resolve(rel: str) -> Path:
       rel_p = PurePosixPath(rel)
       if rel_p.is_absolute() or any(p in ("..", "") for p in rel_p.parts):
           raise PathEscape
       target = (ROOT / rel_p).resolve(strict=False)         # 解析在内，判断在外
       if not target.is_relative_to(ROOT):
           raise PathEscape
       # 逐级确认父目录不是符号链接（防链接替换）
       cur = ROOT
       for part in rel_p.parts[:-1]:
           cur = cur / part
           st = os.lstat(cur)
           if stat.S_ISLNK(st.st_mode):
               raise PathEscape
       return target
   ```

   附加要求：读文件用 `O_NOFOLLOW`；写入前 `lstat` 目标，已存在且为链接则拒绝；返回值统一 `PurePosixPath` 存 DB；大小写不敏感的文件系统上，冲突判定按 `casefold` 归一后再比较。
5. 上传文件名清洗；分片索引范围校验；总大小上限可配置；分片与整体哈希校验。
6. AI 密钥加密存储，日志中脱敏；不把密钥返回前端。
7. 分享口令 bcrypt，票据短期有效；下载次数经 `share_downloads` 原子校验。
8. 后端强制 App 可见性，列表、详情、下载、分享创建全部校验，越权一律 404。
9. 操作审计保留关键字段，不记录密码/密钥。
10. 容器以非 root 运行（PUID/PGID 映射），仅暴露一个端口。
11. **AI / 链接下载目标地址守卫**（§10.4）：拒绝私网、回环、link-local，除非显式放行。
12. **解析隔离**（§5.5）：不可信输入只在受限子进程中处理。
13. **迁移安全**（§14.4）：迁移前自动备份；迁移失败进入只读模式并给出错误页，不带着半迁移的结构继续服务。

---

## 14. 部署

### 14.1 镜像

多阶段构建：

1. Node 20 构建前端 → `/app/static`；
2. Python 3.12-slim 安装运行依赖（`p7zip-full`、`msitools`、`gosu`、`ca-certificates`），复制后端、`migrations/`、`alembic.ini` 与静态资源；
3. 入口脚本根据 `PUID/PGID` 调整 `appuser`，`gosu` 降权启动 uvicorn。

依赖分层（v0.2）：

- `requirements-base.txt`：fastapi、uvicorn、sqlalchemy、alembic、pydantic、passlib/bcrypt、python-jose、httpx、apscheduler、cryptography
- `requirements-parse.txt`：pefile、pillow、（可选）androguard、python-magic
- `requirements-dev.txt`：pytest、ruff、mypy

镜像内固定 `7zz` 版本（`7zz l -slt` 输出格式随版本变化，需与解析器实现对齐），并在 `GET /meta/options` 暴露运行时版本供排查。

**chown 策略（v0.2）**：入口脚本只对 `/data/{db,tmp,icons,meta}` 与 `/data/mount/{inbox,Z,.appmanager}` 顶层做 `chown`（`stat` 比对 uid 不一致才执行），不做递归，避免大目录卡启动；启动时打印一行提示“若文件权限异常请检查 PUID/PGID”。

### 14.2 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| APP_MOUNT_ROOT | `/data/mount` | 用户目录挂载点 |
| APP_DATA_DIR | `/data` | 元数据/临时/图标根 |
| APP_DATABASE_URL | `sqlite:////data/db/appmanager.db` | 可换 PostgreSQL |
| APP_SECRET_KEY | 空 | 生产必填 |
| **APP_AUTO_MIGRATE** | `true` | 启动执行 `alembic upgrade head` |
| **APP_MIGRATION_BACKUP** | `true` | 迁移前备份到 `/data/db/backup` |
| APP_WORKER_ENABLED | `true` | worker + 调度 |
| APP_SCAN_INTERVAL_MINUTES | `30` | 自动扫描 |
| APP_TRASH_RETENTION_DAYS | `30` | 回收站 |
| APP_SYNC_HASH_LIMIT_MB | `64` | 同步哈希阈值 |
| APP_MAX_UPLOAD_MB | `20480` | 上传上限 |
| APP_MAX_DOWNLOAD_MB | `4096` | 链接监控单文件下载上限 |
| APP_UPLOAD_TTL_HOURS | `24` | 未完成上传清理 |
| **APP_JOB_LEASE_SECONDS** | `300` | 任务租约 |
| **APP_PARSE_TIMEOUT_SECONDS** | `120` | 解析子进程超时 |
| **APP_PARSE_MAX_MEMORY_MB** | `1024` | 解析子进程 RLIMIT_AS |
| **APP_AI_ALLOW_PRIVATE** | `false` | 允许 AI Base URL 指向私网 |
| APP_COOKIE_SECURE | `false` | HTTPS 下开启 |
| APP_CORS_ORIGINS | 空 | 开发跨域 |
| APP_TZ | `Asia/Shanghai` | 展示与 `{year}` 计算时区 |
| PUID / PGID | `1000` | 运行用户 |
| TZ | `Asia/Shanghai` | 时区 |

### 14.3 docker-compose 示例

```yaml
services:
  app-manager:
    image: app-manager:latest
    container_name: app-manager
    ports: ["8080:8000"]
    environment:
      # 必填：openssl rand -hex 32
      APP_SECRET_KEY: "${APP_SECRET_KEY:?请设置 APP_SECRET_KEY}"
      PUID: 1026
      PGID: 100
      TZ: Asia/Shanghai
    volumes:
      - /volume1/software:/data/mount
      - ./appmanager-data:/data
    restart: unless-stopped
```

注意：

- `/data` 与 `/data/mount` 必须是不同挂载（或 `/data` 为容器卷），否则数据库会落入同步目录；
- `./appmanager-data` 必须持久化——DB、备份、图标都在里面，换机迁移靠它；
- 若挂载源为只读，启动进入“只读模式”：可浏览、下载，禁止扫描入库与整理，`/storage/status` 明确返回 `storage_readonly`。

### 14.4 迁移（v0.2 新增，P0-1）

1. 启动顺序：`config 校验` → `目录准备` → **`alembic upgrade head`**（`APP_AUTO_MIGRATE`）→ `worker/调度启动` → `uvicorn 启动`。
2. 迁移前：`sqlite3 .backup` 到 `/data/db/backup/appmanager-{ts}.db`，保留最近 3 份；PostgreSQL 场景记录提示“请自行使用 pg_dump”。
3. 迁移失败：不启动服务，uvicorn 起一个最小只读进程，`/api/setup/status` 返回 `migration_failed` + 错误文本 + 备份路径，前端展示“请查看日志或用备份回滚”。
4. 版本可见：`GET /storage/status` 返回 `schema_revision`，设置页系统标签展示。
5. 基线：v0.1 已发布的结构登记为 `0001_initial`，对已有库执行 `alembic stamp 0001_initial`（由入口脚本自动判断：表存在且无 `alembic_version` → `stamp` 后 `upgrade`）。

---

## 15. 关键流程时序

### 15.1 首次启动

1. 容器创建 `/data/{db,tmp,icons,meta}`、`/data/db/backup` 与 `/data/mount/{inbox,Z,.appmanager}`。
2. 执行迁移（备份 → `upgrade head`）。
3. `/api/setup/status` 返回 `initialized=false`、目录状态、`schema_revision`。
4. 前端向导：设置管理员密码、选择来源（根/子目录）、可选开启自动扫描、可选“从 `Z/` 一次性导入”。
5. 创建用户 → 写设置 → 记录来源 → 返回登录态。
6. 用户进入资源库，看到空状态与“立即扫描”。

### 15.2 扫描到整理

```
API /scan → job scan_inbox → worker（租约认领）→ 解析子进程 → App/Artifact
         → source.auto_organize? → job organize_artifact
         → 阶段1 operations(started) → 命名 → 移动/硬链接 → 阶段3 DB 更新
         → 失败/中断 → reconcile 收敛
```

### 15.3 上传

```
POST /uploads → PUT chunks(+sha256) → POST complete（校验+合并）→ inbox/file
             → job scan_inbox → 解析子进程 → artifact
```

### 15.4 崩溃恢复

```
进程重启 → 目录准备 → 迁移 → 僵尸任务回收（租约过期 → pending）
        → reconcile 收尾（operations started → done/compensated）
        → 调度器启动 → worker 循环
```

---

## 16. 里程碑

| 阶段 | 内容 |
| --- | --- |
| M1 骨架 | 设计文档、FastAPI 骨架、**Alembic 基线**、模型、鉴权、目录/来源、扫描基础、前端壳、Docker |
| M2 可用 | exe/archive 解析（**子进程隔离**）、命名/整理（**两阶段 + reconcile**）、上传/下载、任务中心（**租约认领**）、设置 |
| M3 完整 | 分享（ticket 计数）、回收站（硬链接）、用户/ACL（**权限矩阵**）、AI（含地址守卫）、链接监控、批量操作 |
| M4 打磨 | 大型安装包浅解析、对账收敛、Postgres、移动端适配、FTS、测试覆盖、备份导出 |

当前仓库已完成 **M1 骨架**，并贯通扫描入库、设置、用户权限、分享、回收站、分片上传与链接监控的最小可用流程。

**v0.2 的插入点**：

- M1 收尾：C-01（Alembic）、C-04（路径校验）、C-15/C-11/C-10（字段改名与算法，趁未落地）。
- M2 开头：C-03（认领）、C-05（两阶段）、C-06（解析隔离）。
- M2 内：C-02/C-07/C-08/C-09（字段补齐）、C-20（`{ext_dot}`）。
- M3：C-12/C-13/C-16/C-17（权限、分享、404、SSRF）。
- M4：C-22/C-23/C-24（硬链接、备份、路由补齐）。

---

## 17. 风险与决策记录

1. **同一挂载是整理能力的前提**：跨设备移动需复制+校验，慢且可能失败；文档与 UI 均提示。跨卷时强制流式哈希。
2. **`source_root == mount_root` 时受管目录会被同步**：这是用户显式选择，UI 给出警告；选择子目录可规避。
3. **Z 不主动导入**：避免整理后重复入库；首次导入依赖 source/inbox，或使用一次性 `import_library`。
4. **同名 App 合并风险**：自动扫描默认按标准化名称匹配，冲突时保留独立 App 并提示合并，避免误并；合并预留 `merged_into_id`。
5. **SQLite 单写者**：worker 单线程 + WAL + `BEGIN IMMEDIATE`；多实例/高并发切换 PostgreSQL。
6. **大文件解析成本**：默认浅解析 + 异步哈希；禁止在 API 请求内做重解析；解析在子进程、有超时与内存上限。
7. **AI 只做建议**：避免模型幻觉直接污染人工维护的元数据。
8. **删除即移动**：所有删除先进回收站（同卷硬链接）；彻底删除需二次确认且仅 admin。
9. **两阶段优于回滚**（v0.2 新增）：文件系统操作不可回滚，但可收敛。`operations` 先记账，`reconcile` 负责把“半完成”变成“完成”或“补偿”，这是唯一可靠的中断恢复路径。
10. **迁移是一等公民**（v0.2 新增）：schema 变更必须有 Alembic 脚本，禁止在启动时 `create_all`；迁移前备份、失败只读。
11. **隐藏即 404**（v0.2 新增）：ACL 越权统一 404，避免通过状态码枚举。
12. **不可信输入隔离**（v0.2 新增）：任何“解析用户文件”的逻辑都不得在主进程执行。

---

## 附录 A：变更对照（评审问题 → 文档修订）

| 评审 ID | 问题 | 修订位置 |
| --- | --- | --- |
| P0-1 | 无数据库迁移 | §1.1(9)、§2.2、§14.2、**§14.4**、§15.1、§16 |
| P0-2 | claim 非原子 | §3.2 jobs、**§7.1**、§15.4、§17(5) |
| P0-3 | 路径校验不足 | **§13-4**、§12.2、§12.1 |
| P0-4 | 事务边界未定 | **§6.3**、§3.2 operations、**§7.4**、§17(9) |
| P0-5 | 解析无隔离 | §3.2 jobs(type)、**§5.5**、§4.2(5)、§17(6)(12) |
| P1-1 | JWT 失效 | §3.2 users(`token_version`)、§8.6 |
| P1-2 | 分片状态 | §3.2 upload_chunks、§8.3、§12.1 |
| P1-3 | 去重无出口 | §3.2 files(`dedup_state`)、§4.2(6)、**§4.4**、§8.2 |
| P1-4 | category 歧义 | §3.2 apps(`app_group`)、§3.2 artifacts、§6.1、§8.2、§8.7 |
| P1-5 | 版本排序 | §3.2 versions（算法） |
| P1-6 | 权限矩阵 | **§8.7** |
| P1-7 | 分享计数/票据 | §3.2 share_tickets / share_downloads、§12.3、§8.5 |
| P1-8 | available_at | §3.2 jobs |
| P1-9 | source 路径校验 | **§2.1**、§8.4 |
| P1-10 | 目录名用 app_id | **§6.2** |
| P1-11 | 隐藏可枚举 | §8.6、§17(11) |
| P1-12 | 用户删除破坏审计 | §3.2 users(`deleted_at`)、§8.5 |
| P1-13 | AI SSRF | §10.1、**§10.4**、§14.2 |
| P1-14 | Z 无首次导入 | §2.1、**§4.3**、§8.4 |
| P1-15 | 跨卷校验无依据 | **§6.3** 第 3 步 |
| P2 | tags/batch/SSE/备份/路由/冗余字段等 | §8.2、§8.4、§8.5、§8.8、§9.1、§3.2 apps |

---

## 附录 B：待确认事项

以下不影响开工，但需要有明确结论后再冻结接口：

1. 是否需要 `apps.sort_pinyin`（中文排序）——依赖 `pypinyin`（约 1 MB），确认加或明确“按码点排序”。
2. `dedup_cleanup` 是否默认开启，以及 `quarantine` 的自动清理期限。
3. `import_library` 是否允许在已有库上执行第二次（当前严格一次，仅 `z_imported_at is null`）。
4. 回收站硬链接在 SMB/NFS 上是否可用——若不可用退化为移动（启动时自检一次并缓存结论）。
5. 分享 ticket Cookie 与前端 `blob` 下载的兼容性（大文件需 `Content-Disposition` 与流式保存）。
6. `reconcile` 的 `operations(started)` 超时阈值（当前 5 分钟）是否需要按任务类型区分。

---

*本版为设计定稿候选（v0.2）。代码与文档的差异需在 M2 开工前做一次对表，尤其是 §3.2 字段名与 §7.1 认领语句。*

内容由AI生成

---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: 3caf50ae-7329-4aff-b344-f64d77a7aa5a:e517fd23-d286-4be8-a85a-fc9018b348e3
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: 3caf50ae-7329-4aff-b344-f64d77a7aa5a:e517fd23-d286-4be8-a85a-fc9018b348e3
  ReservedCode2: ""
---
