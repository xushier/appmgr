# App Manager v0.2 —— 骨架实现

[![docker](https://github.com/xushier/appmgr/actions/workflows/docker.yml/badge.svg)](https://github.com/xushier/appmgr/actions/workflows/docker.yml)

自托管 NAS 软件库管理服务。本仓库对应 `docs/design-v0.2.md` 的实现，**M1 骨架 + 全部 P0 修订 + 可低成本落地的 P1 项**已经跑通，测试覆盖了其中风险最高的部分。

```
139 passed, 2 skipped   （skip = Windows 未开启创建符号链接权限，链接穿越用例在该平台无法构造）
```

---

## 1. 已实现 / 未实现

### 已实现（可运行、有测试）

| 模块 | 内容 | 对应设计 |
| --- | --- | --- |
| 配置与启动 | 环境变量、目录布局、`uvicorn app.asgi:app`、SPA 静态托管 | §2、§14.2 |
| 数据库 | SQLAlchemy 2 模型 19 张表、Alembic 基线 `0001_initial_schema`、启动自动迁移 + 迁移前备份（保留 3 份） | §3、§14.4 |
| 认证 | bcrypt（SHA-256 预哈希避免 72 字节截断）、JWT + `token_version`、HttpOnly Cookie、Bearer | §8.1、§8.6 |
| 权限 | 权限矩阵、`require_perm`、隐藏 App 统一 404、软删除用户 | §8.7 |
| 路径安全 | `storage.resolve()` 三道校验（绝对路径/`..`、`is_relative_to`、逐级 `lstat` 拒链接）、`O_NOFOLLOW` 读取 | §13-4 |
| 扫描入库 | 递归扫描、受管目录排除、size+mtime 跳过、SHA-256（阈值）、App/Version/Artifact、聚合统计 | §4.2 |
| 去重 | `dedup_state` + 按 `duplicate_of_id` 分组、keep/quarantine/purge | §4.4 |
| 解析 | 文件名解析器、PE（pefile，可选）、归档（7z 列目录，可选）、**子进程隔离 + RLIMIT + 超时 + 输出上限** | §5 |
| 命名 | `{ext}` / `{ext_dot}` 消歧、清洗、保留名、截断、版本 `sort_key` 算法、目录模板、App 根去重 | §6.1、§6.2 |
| 整理 | **两阶段**（operations `started` → 动盘 → `done`）、跨卷流式哈希校验、失败由 reconcile 收敛 | §6.3、§7.4 |
| 任务队列 | 乐观锁认领（`rowcount` 判定）、租约心跳、僵尸回收、指数退避、取消 | §7.1 |
| 回收站 | 同卷硬链接（不可用自动退化移动）、恢复、彻底删除 | §12.4 |
| 上传 | 分片表 `upload_chunks`、每片 SHA-256、合并校验、入队扫描 | §8.3、§12.1 |
| 下载 | Range/206、`Content-Range`、RFC 5987 文件名、`O_NOFOLLOW` | §12.2 |
| 分享 | ticket Cookie（不出现于 URL）、`share_downloads` 首次请求计数、口令、次数/有效期 | §12.3 |
| AI | OpenAI/Anthropic 双协议、Fernet 加密密钥、**私网/link-local 目标守卫**、白名单裁剪 | §10 |
| 链接监控 | direct 条件请求 / json 提取、首次只记基线、大小上限 | §11 |
| 前端 | React 18 + TS + Vite + Tailwind：Segmented 滑块（下拉/tabs 统一）、统一字体、图标取色、可折叠侧栏、资源库统计卡片 + 分片上传 + 密集卡片/详细列表、应用详情按类别分段 + 标签、任务中心（前后对照 + 展开详情 + 清除）、可编辑命名模板、来源最简化（名称/路径/定时/实时监控+稳定检测/手动扫描）、AI 模型列表、多目录运行状态 | §9 |

### 未实现（按里程碑排在后面）

- 前端未做：虚拟滚动（数据量大时才需要）、批量勾选操作、SSE 前端订阅（当前任务中心是 3 秒轮询）、AI 建议一键应用。
- 界面上不再展示受管目录/同步范围等信息（受管目录统一叫 `待整理` / `软件库`，后端判定逻辑保留）。
- `.7z` / `.pkg` 仍需系统里有 `7z`（镜像里已装）；其余格式零外部依赖。
- 少数 `msi` 会把流名做 MSI 私有压缩编码（如 162MB 的 inkscape），此时读不到 `Property` 表；`SummaryInformation` 也被加密的包只能回落文件名——有意降级，不写垃圾数据。
- 非 UDIF 的旧式 dmg（如某些 `xclient.info` 重打包）解不开，回落文件名。
- 资源名被混淆的 APK（`res/-3.png` 这种）找不到启动图标，用首字母色块代替。
- 链接监控页（API 已可用，页面排在下一步）。
- PostgreSQL 分支（模型与索引已按兼容写法，未实测）。
- `import_library` 的向导页（API 已可用）。

---

## 2. 附录 B 的六个决定（已按此实现）

| 项 | 决定 | 代码位置 |
| --- | --- | --- |
| 中文排序 | 不引入拼音依赖，`sort_name` 归一 + 码点排序；`sort_pinyin` 保留空字段待用 | `services/naming.py:normalize_name` |
| `dedup_cleanup` | 默认关闭，需 `settings["dedup"].auto_cleanup=true`；quarantine 永久保留 | `services/handlers.py` + `services/dedup.py` |
| `import_library` | 默认严格一次，admin 可 `?force=true` 补录（靠 `files.path` 唯一约束幂等） | `api/sources.py` |
| 硬链接可用性 | 启动自检一次并缓存，失败自动退化为 move | `services/storage.py:probe_hardlink` |
| 分享下载 | 仅 Cookie（`appm_ticket`，Path 限定），原生导航下载，URL 不带 ticket | `api/shares.py` |
| reconcile 阈值 | move/rename/trash 300s、purge 1800s、默认 600s | `services/reconcile.py:THRESHOLDS` |

---

## 3. 前端

### 3.1 交互约定

- **所有下拉与 tabs 都是 `Segmented`**：一个绝对定位的滑块在选项间平移（`transform` + `width`，300ms 缓动），首帧不播动画避免闪动；选项溢出时横向滚动并自动把选中项滚入视野。
- **字体统一**：`fontFamily.sans` 单一字体栈（系统 UI + 苹方/微软雅黑/思源），表单元素 `font: inherit`，数字用 `tabular-nums`。
- **图标取色**：`useAccent()` 用 canvas 采样图标（按色相分桶、饱和度加权），得到主色后用于：卡片顶部色条、描边、版本 chip 底色、详情页 header 的径向柔光、文件行左侧色条。取不到图标时按名称哈希兜底。
- **侧栏折叠**：顶栏左上角按钮切换，宽度 228 → 68px，折叠后只留图标（悬停有 title），状态存 localStorage。
- **上传**：资源库右上角「上传」支持拖拽/多选，8 MiB 分片、2 路并发、每片带 SHA-256 校验，可取消并清理临时分片；完成后自动入队扫描。
- **筛选可分享**：平台/标签筛选状态放在 URL（`/?tag=VPN&platform=windows`），详情页的平台与标签徽章直接链到对应结果页。
- **日志页**：用原生 `<table>` + `<colgroup>` 固定列宽（不是手写 flex 假表格），所以表头与内容严格对齐；来源/触发、变更前后、耗时直接成列，不用展开就能看。
- **来源卡片**：小卡片网格；路径是徽章（超长截断、hover 显示全量）；定时扫描 / 实时监控各占一行，开关 + 数值输入（单位在框内）；手动扫描与删除一行，删除需二次确认。
- **浏览方式**：默认懒加载（滚动到底部自动加载下一批），可切分页并调每页数量；页面可全宽或居中，卡片可舒适/紧凑。偏好存在浏览器本地，设置 → 界面里改。
- **移动端**：`body { overflow-x: hidden }`，长路径 `overflow-wrap: anywhere`，表格外层 `overflow-x-auto`，卡片 `min-w-0 + truncate`，390px 下无横向溢出（截图自检记录 `scrollW == clientW`）。

```
frontend/
├─ src/
│  ├─ App.tsx            # 路由与鉴权守卫
│  ├─ components/        # Layout（侧栏/顶栏）、ui.tsx（Button/Dialog/Badge/Toast…）
│  ├─ lib/               # api 客户端、类型、auth、theme、格式化
│  └─ pages/             # Login / Library / AppDetail / Jobs / Trash / Shares / Settings / PublicShare
├─ vite.config.ts        # 构建产物直接输出到 ../app/static
└─ tailwind.config.js    # shadcn 风格 CSS 变量 + 明暗主题
```

开发模式（Vite 热更新，`/api` 代理到 8000）：

```bash
cd frontend && npm install
npm run dev          # http://127.0.0.1:5173
```

产出静态文件（FastAPI 直接托管，无需 Node 运行）：

```bash
cd frontend && npm run build     # → app/static/
```

演示数据与截图辅助（开发用）：

```bash
python scripts/seed_demo.py --base http://127.0.0.1:8077 --mount .demo/mount
node frontend/scripts/shot.mjs   # 需要本机 Chrome
```

演示账号：`admin / admin12345`，只读用户 `family / family12345`。

## 4. 本地运行

```bash
python -m pip install -r requirements-base.txt -r requirements-dev.txt

# 前端的构建产物（app/static）不进仓库，本地要先构建一次
cd frontend && npm ci && npm run build && cd ..

# Windows 示例（Linux 用 /data 即可）
export APP_DATA_DIR="$PWD/.devdata"
export APP_MOUNT_ROOT="$PWD/.devmount"
export APP_SECRET_KEY="$(python -c 'import secrets;print(secrets.token_hex(32))')"

mkdir -p .devmount
python -m alembic upgrade head        # 或交给启动流程自动迁移
uvicorn app.asgi:app --port 8000
```

打开 <http://127.0.0.1:8000> 走首次初始化；也可直接：

```bash
curl -X POST localhost:8000/api/setup -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin-password","source_path":"."}'
```

独立 worker（多进程/无 API 场景）：

```bash
python -m app.worker
```

## 4.6 深度审计（2026-12-18）

一次全量审计（后端逻辑 / 安全 / 前端一致性 / 移动端 / 文件提取）修了 15 个实测过的缺陷，
报告见 [`docs/audit-2026-12-18.md`](docs/audit-2026-12-18.md)，回归用例在 `tests/test_audit_fixes.py`。
最严重的三条：上传完成在 Docker 双挂载下必炸（EXDEV）、彻底删除会误删同路径的新文件、
缺失文件恢复后会产生重复 artifact。

## 4.5 目录与挂载

三个受管目录（`待整理` / `软件库` / `.appmanager`）的作用、两个挂载点的分工、以及**怎么改名字**，
见 [`docs/storage-layout.md`](docs/storage-layout.md)。一句话版：

- `/mount` 放你的软件（含三个受管目录，容器根下，与 `/data` 并列），整理/重命名必须和它同盘才能原子移动；
- `/data` 放数据库、图标、备份、上传临时区（与 `/mount` 是两个独立挂载）；
- `待整理` 落文件即入库、`软件库` 只出不进、来源目录只读，三者边界由程序强制；
- 改名用 `APP_INBOX_DIR` / `APP_LIBRARY_DIR` / `APP_INTERNAL_DIR`；v0.2.0 的老目录 `inbox` / `Z` 启动时自动改名迁移。

---

## 5. Docker 与镜像

镜像在 **GHCR**，同时提供 `linux/amd64` 与 `linux/arm64`（Docker 会按本机架构自动挑选）：

```bash
docker pull ghcr.io/xushier/appmgr:latest
# 指定版本（与 git tag 对应）
docker pull ghcr.io/xushier/appmgr:0.2.0
```

`docker-compose.yml` 已指向 `ghcr.io/xushier/appmgr:latest`，填上 `APP_SECRET_KEY` 与挂载路径即可：

```bash
export APP_SECRET_KEY="$(openssl rand -hex 32)"
docker compose up -d
# 访问 http://<nas>:8080
```

`/data`（元数据、备份、图标）与 `/mount`（用户软件目录，容器根下）必须是两个挂载；`appmanager-data` 必须持久化，换机迁移靠它。

想从源码自己构建：`docker build -t app-manager:local .`（多阶段构建，Node 阶段编前端 → Python 运行镜像）。

### 5.1 GitHub Actions 自动构建

`.github/workflows/docker.yml`：

| 触发 | 推送的标签 |
| --- | --- |
| push `main` | `latest`、`sha-<7位>` |
| push tag `v0.2.0` | `latest`、`0.2.0` |

- **arm64 不走 QEMU**：用 GitHub 托管的原生 ARM runner（`ubuntu-24.04-arm`）直接构建 arm64，
  amd64 用 `ubuntu-latest`；两个 job 各自 `push-by-digest`，最后 `docker buildx imagetools create`
  把两份 digest 合成一个多架构 manifest list。
- 需要仓库是公开的（公开仓库的 ARM runner 免费）；私有仓库需要付费的 ARM runner 或改为自建 runner。
- 前端在镜像内用 `node:22-slim` 阶段构建（`npm ci && npm run build`），`app/static` 不进 git。

发版：`git tag v0.2.0 && git push origin v0.2.0`。

## 5.5 识别体检

拿一批真实安装包跑一遍，直接看每个文件的解析结果与失败原因：

```bash
python scripts/diagnose.py 测试文件              # 全部
python scripts/diagnose.py 测试文件 --only exe   # 只看 exe
```

输出含名字/公司/版本/平台/架构/类别/置信度/图标/来源（pe / apk / zip+pe / msi / deb / tar / filename），
末尾给统计与「解析来源分布」——`filename` 占比越高，说明该格式的深度解析还有缺口。

用真实目录建演示库（**硬链接**，不动源文件）：

```bash
python scripts/seed_dir.py 你的目录 --mount .demo/mount
```

---

## 6. 测试

```bash
python -m pytest            # 139 passed, 2 skipped（含 测试文件/ 真实样本）
python -m pytest tests/test_organizer.py -v   # 两阶段与收敛
```

测试重点（与评审问题一一对应）：

| 测试 | 覆盖 |
| --- | --- |
| `test_storage.py` | P0-3：`..`/绝对路径/符号链接父目录/来源指向受管目录 |
| `test_jobs.py` | P0-2：同一任务不被双认领、`available_at` 生效、租约回收、退避与上限、未知类型失败 |
| `test_organizer.py` | P0-4：移动+落库、**移动完成但未提交 → reconcile 补完**、只记账未动盘 → 补偿、缺失标记 |
| `test_scanner.py` | 去重只在有哈希时生效、受管目录/隐藏目录/软链目录跳过、聚合重算 |
| `test_migrations.py` | P0-1：`upgrade` 建全表、可重复执行、部分唯一索引、备份保留 3 份 |
| `test_api.py` | 改密后旧 token 401、隐藏 App 404、上传分片哈希、Range 下载、分享**同一 ticket 只计一次**、整理落 `软件库/`、回收站往返 |
| `test_layout_names.py` | 默认受管目录名（待整理/软件库）、`{library}` 模板、旧目录自动改名 + 路径重写、env 指定时不改 |

## 7. 目录结构

```
app-manager/
├─ app/
│  ├─ asgi.py              # uvicorn 入口
│  ├─ main.py              # create_app：lifespan、迁移、worker、SPA
│  ├─ config.py            # 环境变量 → Settings
│  ├─ db.py                # Engine / Session / WAL pragma
│  ├─ models.py            # 19 张表
│  ├─ schemas.py           # 请求 DTO
│  ├─ security.py          # 密码 / JWT / 权限 / Fernet
│  ├─ migrations_runner.py # Alembic 执行 + 备份
│  ├─ migrations/          # env.py + versions/0001_initial_schema.py, 0002_source_watch.py
│  ├─ api/                 # auth, apps, artifacts, uploads, sources, jobs,
│  │                       # settings, users, shares, misc(trash/tags/dedup/links/system)
│  ├─ services/
│  │  ├─ storage.py        # 路径安全、硬链接探测、跨卷哈希
│  │  ├─ naming.py         # 模板、清洗、sort_key
│  │  ├─ jobs.py           # 队列与认领
│  │  ├─ organizer.py      # 两阶段
│  │  ├─ reconcile.py      # 收敛
│  │  ├─ trash.py          # 回收站
│  │  ├─ scanner.py        # 扫描入库
│  │  ├─ dedup.py          # 重复处置
│  │  ├─ ai.py             # AI 客户端 + 地址守卫
│  │  ├─ watcher.py        # 链接监控
│  │  ├─ handlers.py       # 任务处理器
│  │  ├─ settings_service.py
│  │  ├─ fsmonitor.py      # 实时监控 + 文件写稳检测
│  │  └─ parsers/          # base / filename / pe / exe / archive / dmg / msi / apk / arsc / fpk / container / registry / child
│  └─ static/              # 前端构建产物（npm run build 生成）
├─ frontend/               # React + Vite 源码
├─ scripts/                # diagnose.py（批量识别体检）, seed_dir.py（硬链接挂载真实目录）
│                          # seed_real.py / make_icons.py / shot.mjs
├─ docs/storage-layout.md  # 挂载点与受管目录说明
├─ tests/
├─ docker/entrypoint.sh
├─ Dockerfile / docker-compose.yml
├─ alembic.ini / pyproject.toml
└─ requirements-*.txt
```

## 8. 实现时做的几个取舍

1. **认领不用 `RETURNING`**：先取候选 id，再 `UPDATE ... WHERE id=:id AND status='pending'` 判 `rowcount`。语义等价、SQLite/PG 都稳，也更好解释。
2. **`reconcile` 是唯一收尾者**：启动、`reconcile_library` 任务、定时器都会调用它；`organizer` 自己不做“尽力回滚”。
3. **`artifacts.metadata` 用 `artifact_metadata` 属性映射**：`metadata` 在 Declarative 里是保留名，列名仍是 `metadata`。
4. **隐藏即 404**：`visible_app_or_404()` 一把梭，列表/详情/下载/分享创建全部复用。
5. **回收站硬链接**：`os.link` + `unlink`，恢复是反向 link；探测失败自动退化 `move`。
6. **解析子进程**：`python -m app.services.parsers.child`，Windows 上没有 `resource` 模块，RLIMIT 只在 POSIX 生效（超时与输出上限仍在）。
7. **前端不用组件库**：只保留 Tailwind + 手写 shadcn 风格组件，依赖少、构建快（gzip 后约 79 KB JS），样式变量集中在 `index.css`。
8. **图标用首字母渐变块**：没有真实图标时也有稳定的视觉块，取色由名称哈希决定。


- **AI 分类 + 标签**：`app/services/taxonomy.py` 给一份词表（12 个互斥分类 + 60 余个功能标签），`POST /apps/{id}/ai-classify` 让模型返回「1 个最契合分类 + 最多 3 个标签」，界面只展示为可点击的建议；自动模式（`ai.auto_classify`，默认开）在扫描入库且应用还没有分类/标签时排 `ai_classify` 任务，只填空位、不覆盖人工填写。**只发文字**（软件名、发行商、现有分类与标签），不再把图标发给模型——省掉请求体积、也避免超时。
- **编辑资料下拉**：开发商 / 分类用可搜索下拉（允许新值），标签是多选（最多 3 个，可自定义）；选项来自 `GET /meta/taxonomy`（词表 + 库里已用）。
- **列表视图**：加宽为 软件/分类/标签/平台/版本/大小/文件/更新 九列；修复「文件」表头乱码。
- **详情页文件**：第一级改为 tabs（全部 / 各安装包类别，带数量），文件用卡片网格（sm 2 列、xl 3 列）。

## 9. 下一步建议

1. 前端继续：`openapi-typescript` 从 `/openapi.json` 生成类型替手写 DTO；任务中心改 SSE；批量勾选与虚拟滚动。
2. 在镜像里验证 `pefile` / `7z` 的真实解析质量（本机缺失，只测了回退路径）。
3. 补齐 AI 建议应用（`recognized_by=ai` + 用户确认后落库）与链接监控页面。
4. 上 PostgreSQL 跑一遍迁移与认领竞争测试（`FOR UPDATE SKIP LOCKED` 分支）。

内容由AI生成

---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: d638ee54-de8c-4c57-bf18-6153a52e7ea8:0c34c433-e302-4b47-8c09-7b435cc2e7e6
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: d638ee54-de8c-4c57-bf18-6153a52e7ea8:0c34c433-e302-4b47-8c09-7b435cc2e7e6
  ReservedCode2: ""
---
