import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  CloudUpload,
  LayoutGrid,
  List,
  ListTodo,
  Loader2,
  Package,
  RefreshCw,
  ScanLine,
  Search,
} from 'lucide-react'
import { api } from '@/lib/api'
import type { AppFacets, AppSummary, LibraryStats, Page } from '@/lib/types'
import { PLATFORM_LABELS } from '@/lib/types'
import { cn, formatSize, relativeTime } from '@/lib/utils'
import { AppCard } from '@/components/AppCard'
import { AppIcon } from '@/components/AppIcon'
import { UploadDialog } from '@/components/UploadDialog'
import { PlatformIcon, PlatformIcons } from '@/components/PlatformIcon'
import { Badge, Button, Segmented, VerticalSegmented, useToast } from '@/components/ui'

const PAGE_SIZE = 48

const PLATFORM_OPTIONS = [
  { value: '', label: '全部平台' },
  ...Object.entries(PLATFORM_LABELS).map(([value, label]) => ({
    value,
    label,
    icon: <PlatformIcon platform={value} size="sm" />,
  })),
]

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'low_confidence', label: '待确认' },
  { value: 'missing', label: '文件缺失' },
]

const SORT_OPTIONS = [
  { value: 'name', label: '按名称' },
  { value: 'updated', label: '按更新时间' },
  { value: 'size', label: '按体积' },
  { value: 'artifacts', label: '按文件数' },
]

type View = 'grid' | 'list'

const SCROLL_PREFIX = 'appm:scroll:'

export function Library() {
  const navigate = useNavigate()
  const { push } = useToast()
  const [params, setParams] = useSearchParams()
  const location = useLocation()

  const q = params.get('q') ?? ''
  // 左侧索引：分类（App.app_group）还是标签（Tag）
  const indexMode: 'group' | 'tag' = params.get('index') === 'tag' ? 'tag' : 'group'
  const group = params.get('app_group') ?? ''
  const tag = params.get('tag') ?? ''
  const platform = params.get('platform') ?? ''
  const status = params.get('status') ?? ''
  const sort = params.get('sort') ?? 'name'
  const view: View = params.get('view') === 'list' ? 'list' : 'grid'
  const page = Number(params.get('page') || '1') || 1

  const [search, setSearch] = useState(q)
  const [items, setItems] = useState<AppSummary[]>([])
  const [total, setTotal] = useState(0)
  const [stats, setStats] = useState<LibraryStats | null>(null)
  const [facets, setFacets] = useState<AppFacets | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [uploadOpen, setUploadOpen] = useState(false)
  const abortRef = useRef<AbortController | null>(null)

  const update = useCallback(
    (values: Record<string, string | null>) => {
      const next = new URLSearchParams(params)
      Object.entries(values).forEach(([key, value]) => {
        if (value === null || value === '') next.delete(key)
        else next.set(key, value)
      })
      setParams(next, { replace: true })
    },
    [params, setParams],
  )

  const queryString = useMemo(() => {
    const search = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE), sort })
    if (q) search.set('q', q)
    if (group) search.set('app_group', group)
    if (tag) search.set('tag', tag)
    if (platform) search.set('platform', platform)
    if (status) search.set('status', status)
    return search.toString()
  }, [page, sort, q, group, tag, platform, status])

  const load = useCallback(
    async (soft = false) => {
      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller
      if (soft) setRefreshing(true)
      else setLoading(true)
      try {
        const [result, statsResult, facetResult] = await Promise.all([
          api.get<Page<AppSummary>>(`/apps?${queryString}`, controller.signal),
          api.get<LibraryStats>('/apps/stats', controller.signal),
          api.get<AppFacets>('/apps/facets', controller.signal),
        ])
        setItems(result.items)
        setTotal(result.total)
        setStats(statsResult)
        setFacets(facetResult)
      } catch (error) {
        if (controller.signal.aborted) return
        push(error instanceof Error ? error.message : '加载失败', 'err')
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [queryString, push],
  )

  useEffect(() => {
    void load()
  }, [load])

  // ---- 返回时恢复滚动位置 ----
  // 以 history entry 的 key 为键：浏览器「后退」回到的是同一条记录，
  // 所以能拿到离开时的位置；筛选/翻页会换 key，自然回到顶部。
  const scrollKey = `${SCROLL_PREFIX}${location.key}`
  const restoredFor = useRef<string | null>(null)
  const canSaveScroll = useRef(false)

  useEffect(() => {
    const onScroll = () => {
      if (!canSaveScroll.current) return
      try {
        sessionStorage.setItem(scrollKey, String(window.scrollY))
      } catch {
        /* 存储满了也不影响功能 */
      }
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [scrollKey])

  useLayoutEffect(() => {
    if (loading || restoredFor.current === scrollKey) return
    restoredFor.current = scrollKey
    let saved = 0
    try {
      saved = Number(sessionStorage.getItem(scrollKey) || '0') || 0
    } catch {
      saved = 0
    }
    if (saved > 0) window.scrollTo({ top: saved, behavior: 'instant' as ScrollBehavior })
    // 等布局稳定后再允许写入，避免恢复过程中的强制截断把记录冲成 0
    const frame = window.requestAnimationFrame(() => {
      canSaveScroll.current = true
    })
    return () => window.cancelAnimationFrame(frame)
  }, [loading, scrollKey])

  useEffect(() => setSearch(q), [q])

  useEffect(() => {
    if (search === q) return
    const timer = window.setTimeout(() => update({ q: search.trim() || null, page: null }), 320)
    return () => window.clearTimeout(timer)
  }, [search, q, update])

  async function scan() {
    setScanning(true)
    try {
      await api.post('/scan', { target: 'inbox' })
      push('已加入扫描队列', 'ok')
      window.setTimeout(() => void load(true), 1200)
    } catch (error) {
      push(error instanceof Error ? error.message : '扫描失败', 'err')
    } finally {
      setScanning(false)
    }
  }

  const filtersActive = Boolean(q || group || tag || platform || status)
  const activeFilterCount = [q, group, tag, platform, status].filter(Boolean).length
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE))

  function clearFilters() {
    const next = new URLSearchParams()
    if (view === 'list') next.set('view', 'list')
    setSearch('')
    setParams(next, { replace: true })
  }

  const indexOptions = [
    { value: '', label: '全部应用', count: facets?.total },
    ...((indexMode === 'tag' ? facets?.tags : facets?.groups) ?? []).map((item) => ({
      value: item.value,
      label: item.label,
      count: item.count,
    })),
  ]
  const indexValue = indexMode === 'tag' ? tag : group
  const setIndexValue = (value: string) =>
    update(indexMode === 'tag' ? { tag: value || null, page: null } : { app_group: value || null, page: null })

  function toggleStatus(value: 'missing' | 'low_confidence') {
    update({ status: status === value ? null : value, page: null })
  }

  return (
    <div className="w-full pb-2">
      <section className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <StatPill
            icon={Package}
            label="应用"
            value={stats?.apps}
            hint={stats ? `${stats.artifacts} 个文件 · ${formatSize(stats.total_size)}` : undefined}
          />
          <StatPill
            icon={AlertTriangle}
            label="文件缺失"
            value={stats?.missing}
            warn
            active={status === 'missing'}
            onClick={() => toggleStatus('missing')}
          />
          <StatPill
            icon={CircleHelp}
            label="待确认"
            value={stats?.low_confidence}
            warn
            active={status === 'low_confidence'}
            onClick={() => toggleStatus('low_confidence')}
          />
          <StatPill
            icon={ListTodo}
            label="待处理"
            value={stats?.pending_jobs}
            onClick={() => navigate('/jobs')}
          />
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <Button variant="secondary" size="sm" onClick={() => void load(true)} disabled={refreshing}>
            <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
            刷新
          </Button>
          <Button variant="secondary" size="sm" onClick={() => void scan()} disabled={scanning}>
            {scanning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ScanLine className="h-3.5 w-3.5" />}
            扫描待整理
          </Button>
          <Button size="sm" variant="primary" onClick={() => setUploadOpen(true)}>
            <CloudUpload className="h-3.5 w-3.5" />
            上传软件
          </Button>
        </div>
      </section>

      <div className="sticky top-14 z-10 -mx-3 mt-3 border-y border-line/70 bg-bg/90 px-3 py-2 backdrop-blur-md sm:-mx-5 sm:px-5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-0 flex-1 sm:max-w-md">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="搜索软件名称、开发商…"
              aria-label="搜索软件名称、开发商"
              className="h-9 w-full rounded-lg border border-line bg-elevated/70 pl-8 pr-2.5 text-sm outline-none transition focus:border-accent/60"
            />
          </div>
          <Segmented
            size="sm"
            className="ml-auto shrink-0"
            value={view}
            onChange={(value) => update({ view: value === 'list' ? 'list' : null })}
            options={[
              { value: 'grid', label: '卡片', icon: <LayoutGrid className="h-3.5 w-3.5" /> },
              { value: 'list', label: '列表', icon: <List className="h-3.5 w-3.5" /> },
            ]}
            label="视图切换"
          />
        </div>
        <div className="mt-2 flex items-center gap-2 overflow-x-auto pb-0.5">
          <Segmented
            size="sm"
            scroll
            options={PLATFORM_OPTIONS}
            value={platform}
            onChange={(value) => update({ platform: value, page: null })}
            label="平台筛选"
          />
          <span className="h-5 w-px shrink-0 bg-line" aria-hidden />
          <Segmented
            size="sm"
            scroll
            options={STATUS_OPTIONS}
            value={status}
            onChange={(value) => update({ status: value, page: null })}
            label="状态筛选"
          />
          <span className="h-5 w-px shrink-0 bg-line" aria-hidden />
          <Segmented
            size="sm"
            scroll
            options={SORT_OPTIONS}
            value={sort}
            onChange={(value) => update({ sort: value, page: null })}
            label="排序方式"
          />
        </div>
      </div>

      <div className="mt-4 grid items-start gap-4 lg:grid-cols-[144px_minmax(0,1fr)]">
        <aside className="min-w-0 lg:sticky lg:top-[152px]">
          <Segmented
            size="xs"
            full
            value={indexMode}
            onChange={(value) =>
              update({
                index: value === 'tag' ? 'tag' : null,
                app_group: null,
                tag: null,
                page: null,
              })
            }
            options={[
              { value: 'group', label: '分类' },
              { value: 'tag', label: '标签' },
            ]}
            label="索引方式"
          />
          {/* 窄屏放不下纵向索引：横向滑块代替 */}
          <div className="mt-1.5 lg:hidden">
            <Segmented
              size="xs"
              scroll
              options={indexOptions}
              value={indexValue}
              onChange={setIndexValue}
              label={indexMode === 'tag' ? '标签索引' : '分类索引'}
            />
          </div>
          <div className="hidden lg:block">
            <VerticalSegmented
              className="mt-1.5"
              label={indexMode === 'tag' ? '标签索引' : '分类索引'}
              value={indexValue}
              onChange={setIndexValue}
              options={indexOptions}
            />
          </div>
        </aside>

        <div className="min-w-0">
          {filtersActive || (refreshing && !loading) ? (
            <div className="mb-2.5 flex min-h-5 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
              {filtersActive ? (
                <>
                  <span>已应用 {activeFilterCount} 项筛选</span>
                  <button
                    type="button"
                    onClick={clearFilters}
                    className="rounded-sm underline-offset-2 transition hover:text-ink hover:underline"
                  >
                    清除筛选
                  </button>
                </>
              ) : null}
              {refreshing && !loading ? (
                <span className="inline-flex items-center gap-1">
                  <Loader2 className="h-3 w-3 animate-spin" />
                  刷新中
                </span>
              ) : null}
            </div>
          ) : null}

          {loading ? (
            <LibrarySkeleton view={view} />
          ) : items.length === 0 ? (
            <div className="card grid place-items-center px-4 py-14 text-center">
              <Package className="h-8 w-8 text-muted/60" />
              <p className="mt-2 text-sm font-medium">
                {filtersActive ? '没有匹配的软件' : '应用库还是空的'}
              </p>
              <p className="mt-1 max-w-sm text-xs leading-relaxed text-muted">
                {filtersActive
                  ? '尝试更换关键词，或清除当前筛选条件。'
                  : '把安装包放入映射目录或待整理，然后点击「扫描待整理」。'}
              </p>
              <div className="mt-3">
                {filtersActive ? (
                  <Button variant="secondary" size="sm" onClick={clearFilters}>
                    清除筛选
                  </Button>
                ) : (
                  <Button size="sm" variant="primary" onClick={() => void scan()} disabled={scanning}>
                    <ScanLine className="h-3.5 w-3.5" /> 扫描待整理
                  </Button>
                )}
              </div>
            </div>
          ) : view === 'grid' ? (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
              {items.map((app) => (
                <AppCard key={app.id} app={app} />
              ))}
            </div>
          ) : (
            <div className="card overflow-hidden">
              <div className="hidden grid-cols-[minmax(0,2.3fr)_84px_minmax(0,1.5fr)_88px_72px_84px_56px_84px_18px] items-center gap-3 border-b border-line/70 bg-elevated/50 px-4 py-2 text-[12px] font-medium tracking-wide text-muted xl:grid">
                <span>软件</span>
                <span>分类</span>
                <span>标签</span>
                <span>平台</span>
                <span className="text-right">版本</span>
                <span className="text-right">大小</span>
                <span className="text-right">文件</span>
                <span className="text-right">更新</span>
                <span aria-hidden />
              </div>
              <div className="divide-y divide-line/70">
                {items.map((app) => (
                  <AppRow key={app.id} app={app} />
                ))}
              </div>
            </div>
          )}

          {total > 0 ? (
            <div className="mt-4 flex items-center justify-between text-xs text-muted">
              <span>共 {total} 个应用</span>
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  aria-label="上一页"
                  disabled={page <= 1}
                  onClick={() => update({ page: String(page - 1) })}
                >
                  <ChevronLeft className="h-4 w-4" />
                </Button>
                <span className="tabular-nums">
                  {page} / {totalPages}
                </span>
                <Button
                  variant="secondary"
                  size="sm"
                  aria-label="下一页"
                  disabled={page >= totalPages}
                  onClick={() => update({ page: String(page + 1) })}
                >
                  <ChevronRight className="h-4 w-4" />
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      </div>

      {uploadOpen ? (
        <UploadDialog open onClose={() => setUploadOpen(false)} onUploaded={() => void load(true)} />
      ) : null}
    </div>
  )
}

function StatPill({
  icon: Icon,
  label,
  value,
  hint,
  warn,
  active,
  onClick,
}: {
  icon: typeof Package
  label: string
  value?: number
  hint?: string
  warn?: boolean
  active?: boolean
  onClick?: () => void
}) {
  const className = cn(
    'inline-flex min-w-0 items-center gap-1.5 rounded-lg border border-line/70 bg-elevated/50 px-2 py-1 text-xs transition',
    onClick && 'hover:border-line hover:bg-elevated',
    active && 'border-accent/40 bg-elevated',
  )
  const content = (
    <>
      <Icon className={cn('h-3.5 w-3.5 shrink-0', warn && value ? 'text-warn' : 'text-muted')} />
      <span className="truncate text-muted">{label}</span>
      <span className="num font-semibold tabular-nums text-ink">{value ?? '—'}</span>
      {hint ? (
        <span className="hidden truncate text-[12px] text-muted/80 sm:inline" title={hint}>
          {hint}
        </span>
      ) : null}
    </>
  )
  if (!onClick) return <div className={className}>{content}</div>
  return (
    <button type="button" onClick={onClick} aria-pressed={active} className={className}>
      {content}
    </button>
  )
}

function appMetaLine(app: AppSummary) {
  return [app.app_group, formatSize(app.total_size), `${app.artifact_count} 个文件`, relativeTime(app.updated_at)]
    .filter(Boolean)
    .join(' · ')
}

function AppRow({ app }: { app: AppSummary }) {
  return (
    <Link
      to={`/apps/${app.id}`}
      className="group grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-4 py-2.5 transition hover:bg-elevated/60 xl:grid-cols-[minmax(0,2.3fr)_84px_minmax(0,1.5fr)_88px_72px_84px_56px_84px_18px]"
    >
      <div className="flex min-w-0 items-center gap-3">
        <AppIcon app={app} size="sm" />
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-sm font-medium group-hover:text-accent">{app.name}</span>
            {app.low_confidence_count > 0 ? <Badge tone="warn">待确认</Badge> : null}
          </div>
          <p className="mt-0.5 truncate text-xs text-muted">{app.developer || '未知开发商'}</p>
          <p className="mt-0.5 truncate text-xs text-muted xl:hidden">{appMetaLine(app)}</p>
        </div>
      </div>
      <span className="hidden truncate text-xs text-muted xl:block">{app.app_group || '未分类'}</span>
      <div className="hidden min-w-0 items-center gap-1 overflow-hidden xl:flex">
        {app.tags.length === 0 ? (
          <span className="text-xs text-muted/60">—</span>
        ) : (
          app.tags.slice(0, 3).map((name) => (
            <span
              key={name}
              className="max-w-[72px] truncate rounded bg-elevated px-1.5 text-[12px] leading-[18px] text-muted"
              title={name}
            >
              {name}
            </span>
          ))
        )}
      </div>
      <div className="hidden items-center gap-1.5 xl:flex">
        <PlatformIcons platforms={app.platforms.slice(0, 4)} />
      </div>
      <span className="num hidden truncate text-right text-xs text-muted xl:block">
        {app.latest_version_label ? `v${app.latest_version_label}` : '—'}
      </span>
      <span className="num hidden text-right text-xs text-muted xl:block">{formatSize(app.total_size)}</span>
      <span className="num hidden text-right text-xs text-muted xl:block">{app.artifact_count} 个</span>
      <span className="hidden text-right text-xs text-muted xl:block">{relativeTime(app.updated_at)}</span>
      <span className="hidden justify-end text-muted xl:flex">
        <ChevronRight className="h-4 w-4" />
      </span>
      <ChevronRight className="h-4 w-4 shrink-0 text-muted xl:hidden" />
    </Link>
  )
}

function LibrarySkeleton({ view }: { view: View }) {
  if (view === 'list') {
    return (
      <div className="card overflow-hidden" aria-busy="true">
        {Array.from({ length: 6 }).map((_, index) => (
          <div key={index} className="flex items-center gap-3 border-b border-line/70 px-4 py-3 last:border-b-0">
            <div className="h-9 w-9 animate-pulse rounded-lg bg-line/50" />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="h-3 w-1/3 animate-pulse rounded bg-line/50" />
              <div className="h-2.5 w-2/3 animate-pulse rounded bg-line/40" />
            </div>
            <div className="h-3 w-16 animate-pulse rounded bg-line/40" />
          </div>
        ))}
      </div>
    )
  }
  return (
    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5" aria-busy="true">
      {Array.from({ length: 6 }).map((_, index) => (
        <div key={index} className="card flex flex-col p-4">
          <div className="flex items-center gap-3">
            <div className="h-11 w-11 animate-pulse rounded-xl bg-line/50" />
            <div className="flex-1 space-y-2">
              <div className="h-3 w-1/2 animate-pulse rounded bg-line/50" />
              <div className="h-2.5 w-1/3 animate-pulse rounded bg-line/40" />
            </div>
          </div>
          <div className="mt-3 h-5 w-2/3 animate-pulse rounded-full bg-line/40" />
          <div className="mt-3 h-2.5 w-1/2 animate-pulse rounded bg-line/40" />
        </div>
      ))}
    </div>
  )
}