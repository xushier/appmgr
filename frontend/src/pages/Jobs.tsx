import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronDown,
  CircleSlash,
  Clock,
  Eraser,
  Loader2,
  Play,
  RefreshCw,
  Square,
  User as UserIcon,
} from 'lucide-react'
import { api } from '@/lib/api'
import { JOB_LABELS, type Job, type Page, type Source, type SystemLog } from '@/lib/types'
import { cn, displayPath, formatTime, relativeTime, shortDisplayPath } from '@/lib/utils'
import { Button, Dialog, EmptyState, Segmented, Spinner, useToast } from '@/components/ui'
import { PageHeader } from '@/components/PageHeader'

type Tab = 'ops' | 'system'
type Tone = 'ok' | 'warn' | 'err' | 'neutral' | 'accent'

const STATUS: Record<Job['status'], { label: string; tone: Tone }> = {
  pending: { label: '排队', tone: 'warn' },
  running: { label: '执行', tone: 'accent' },
  success: { label: '成功', tone: 'ok' },
  failed: { label: '失败', tone: 'err' },
  canceled: { label: '取消', tone: 'neutral' },
}

const LEVEL_TONE: Record<string, Tone> = {
  DEBUG: 'neutral',
  INFO: 'ok',
  WARNING: 'warn',
  ERROR: 'err',
  CRITICAL: 'err',
}

function clockOf(iso: string | null | undefined): string {
  if (!iso) return '--:--:--'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '--:--:--'
  return date.toLocaleTimeString('zh-CN', { hour12: false })
}

function StatusDot({ tone }: { tone: Tone }) {
  const color =
    tone === 'ok' ? 'text-ok' : tone === 'warn' ? 'text-warn' : tone === 'err' ? 'text-err' : tone === 'accent' ? 'text-accent' : 'text-muted'
  const Icon =
    tone === 'ok' ? Check : tone === 'err' ? AlertTriangle : tone === 'warn' ? Clock : tone === 'accent' ? Loader2 : CircleSlash
  return <Icon className={cn('h-3 w-3 shrink-0', color, tone === 'accent' && 'animate-spin')} />
}

export function Logs() {
  const { push } = useToast()
  const [tab, setTab] = useState<Tab>('ops')

  return (
    <div className="space-y-3">
      <PageHeader
        eyebrow="Logs · 运行记录"
        title="日志"
        description="操作日志记录每次任务执行的前后变化，系统日志是服务运行时的输出。"
      />
      <div className="flex flex-wrap items-center gap-2">
        <Segmented
          value={tab}
          onChange={(next) => setTab(next as Tab)}
          options={[
            { value: 'ops', label: '操作日志' },
            { value: 'system', label: '系统日志' },
          ]}
        />
      </div>
      {tab === 'ops' ? <OpLogs onToast={push} /> : <SystemLogs onToast={push} />}
    </div>
  )
}

/* ---------------- 操作日志 ---------------- */

function OpLogs({ onToast }: { onToast: (text: string, tone?: 'ok' | 'err') => void }) {
  const [status, setStatus] = useState<'' | Job['status']>('')
  const [items, setItems] = useState<Job[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [sources, setSources] = useState<Source[]>([])
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const [confirmClear, setConfirmClear] = useState(false)
  const [busy, setBusy] = useState<number | null>(null)

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams({ page: '1', page_size: '200' })
      if (status) params.set('status', status)
      const result = await api.get<Page<Job>>(`/jobs?${params}`)
      setItems(result.items)
      setTotal(result.total)
    } catch (error) {
      onToast(error instanceof Error ? error.message : '加载失败', 'err')
    } finally {
      setLoading(false)
    }
  }, [status, onToast])

  useEffect(() => {
    void load()
    void api
      .get<{ items: Source[] }>('/sources')
      .then((result) => setSources(result.items))
      .catch(() => setSources([]))
  }, [load])

  useEffect(() => {
    const timer = window.setInterval(() => void load(), 4000)
    return () => window.clearInterval(timer)
  }, [load])

  const sourceName = useCallback(
    (id?: unknown) => sources.find((source) => source.id === id)?.name,
    [sources],
  )

  const toggle = useCallback((id: number) => {
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])

  async function run(job: Job) {
    setBusy(job.id)
    try {
      await api.post(`/jobs/${job.id}/run`)
      await load()
    } catch (error) {
      onToast(error instanceof Error ? error.message : '执行失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  async function cancel(job: Job) {
    setBusy(job.id)
    try {
      await api.post(`/jobs/${job.id}/cancel`)
      await load()
    } catch (error) {
      onToast(error instanceof Error ? error.message : '取消失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  async function clear() {
    try {
      const result = await api.post<{ removed: number }>('/jobs/clear')
      onToast(`已清除 ${result.removed} 条`, 'ok')
      setConfirmClear(false)
      await load()
    } catch (error) {
      onToast(error instanceof Error ? error.message : '清除失败', 'err')
    }
  }

  const finished = items.filter((job) => ['success', 'failed', 'canceled'].includes(job.status)).length

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Segmented
          value={status}
          onChange={(next) => setStatus(next as typeof status)}
          options={[
            { value: '', label: '全部' },
            { value: 'running', label: '执行中' },
            { value: 'pending', label: '排队' },
            { value: 'success', label: '成功' },
            { value: 'failed', label: '失败' },
          ]}
        />
        <div className="ml-auto flex items-center gap-1.5">
          <span className="text-[12px] text-muted">共 {total} 条</span>
          <Button size="sm" variant="ghost" onClick={() => void load()}>
            <RefreshCw className="h-3.5 w-3.5" /> 刷新
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirmClear(true)} disabled={finished === 0}>
            <Eraser className="h-3.5 w-3.5" /> 清除已结束
          </Button>
        </div>
      </div>

      {loading ? (
        <div className="card grid place-items-center py-20">
          <Spinner />
        </div>
      ) : items.length === 0 ? (
        <div className="card">
          <EmptyState icon={<Clock className="h-5 w-5" />} title="还没有操作记录" hint="扫描、整理、重命名都会在这里留下一条记录。" />
        </div>
      ) : (
        <div className="card overflow-hidden">
          <table className="w-full table-fixed">
            <colgroup>
              <col className="w-[78px]" />
              <col className="w-[104px]" />
              <col className="w-[52px]" />
              <col className="w-[148px]" />
              <col />
              <col className="w-[62px]" />
              <col className="w-[74px]" />
              <col className="w-[30px]" />
            </colgroup>
            <thead className="border-b border-line bg-elevated/40">
              <tr>
                <th className="th">时间</th>
                <th className="th">类型</th>
                <th className="th text-right">编号</th>
                <th className="th">来源 / 对象</th>
                <th className="th">内容</th>
                <th className="th text-right">耗时</th>
                <th className="th">状态</th>
                <th className="th" aria-label="展开" />
              </tr>
            </thead>
            <tbody>
              {items.map((job) => {
                const open = expanded.has(job.id)
                return (
                  <Fragment key={job.id}>
                    <tr className={cn('border-b border-line/50 transition hover:bg-elevated/40', open && 'bg-elevated/30')}>
                      <td className="px-2.5 py-1.5 font-mono text-[12px] text-muted">{clockOf(job.created_at)}</td>
                      <td className="px-2.5 py-1.5">
                        <span className="flex min-w-0 items-center gap-1.5">
                          <StatusDot tone={STATUS[job.status].tone} />
                          <span className="truncate text-[12.5px]">{JOB_LABELS[job.type] ?? job.type}</span>
                        </span>
                      </td>
                      <td className="px-2.5 py-1.5 text-right font-mono text-[12px] text-muted">#{job.id}</td>
                      <td className="px-2.5 py-1.5">
                        <span className="block truncate text-[12px] text-muted" title={sourceOf(job, sourceName)}>
                          {sourceOf(job, sourceName)}
                        </span>
                      </td>
                      <td className="px-2.5 py-1.5">
                        <button onClick={() => toggle(job.id)} className="block w-full text-left">
                          <Summary job={job} sourceName={sourceName} />
                        </button>
                      </td>
                      <td className="px-2.5 py-1.5 text-right font-mono text-[12px] text-muted">
                        {job.duration_ms != null ? `${job.duration_ms}ms` : '-'}
                      </td>
                      <td className="px-2.5 py-1.5">
                        <span
                          className={cn(
                            'text-[12px]',
                            STATUS[job.status].tone === 'ok' && 'text-ok',
                            STATUS[job.status].tone === 'err' && 'text-err',
                            STATUS[job.status].tone === 'warn' && 'text-warn',
                            STATUS[job.status].tone === 'accent' && 'text-accent',
                            STATUS[job.status].tone === 'neutral' && 'text-muted',
                          )}
                        >
                          {STATUS[job.status].label}
                        </span>
                      </td>
                      <td className="px-2 py-1.5">
                        <button
                          onClick={() => toggle(job.id)}
                          className="grid h-5 w-5 place-items-center rounded text-muted transition hover:bg-elevated hover:text-ink"
                          aria-label={open ? '收起' : '展开'}
                        >
                          <ChevronDown className={cn('h-3 w-3 transition', open && 'rotate-180')} />
                        </button>
                      </td>
                    </tr>
                    {open && (
                      <tr className="border-b border-line/50 bg-elevated/20">
                        <td colSpan={8} className="px-2.5 py-2">
                          <OpDetail job={job} busy={busy === job.id} onRun={() => void run(job)} onCancel={() => void cancel(job)} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <Dialog open={confirmClear} onClose={() => setConfirmClear(false)} title="清除已结束的记录">
        <p className="text-[13px] leading-relaxed text-muted">
          会删除 <span className="num font-medium text-ink">{finished}</span> 条成功/失败/已取消的记录，
          队列中的任务不受影响。审计用的文件操作记录不会被删除。
        </p>
        <div className="mt-4 flex justify-end gap-1.5">
          <Button variant="secondary" size="sm" onClick={() => setConfirmClear(false)}>
            取消
          </Button>
          <Button variant="danger" size="sm" onClick={() => void clear()}>
            确认清除
          </Button>
        </div>
      </Dialog>
    </div>
  )
}

function summaryOf(job: Job, sourceName: (id?: unknown) => string | undefined): string {
  const payload = job.payload ?? {}
  if (job.before || job.after) return `${shortDisplayPath(job.before, 2)} → ${shortDisplayPath(job.after, 2)}`
  const stats = (job.result as { stats?: Record<string, number> } | null)?.stats
  if (stats) {
    const parts = [
      `新增 ${stats.created ?? 0}`,
      stats.skipped ? `跳过 ${stats.skipped}` : null,
      stats.duplicate ? `重复 ${stats.duplicate}` : null,
      stats.failed ? `失败 ${stats.failed}` : null,
    ].filter(Boolean)
    return `扫描 ${stats.total ?? 0} 个文件 · ${parts.join(' · ')}`
  }
  const result = job.result as Record<string, unknown> | null
  if (job.type === 'reconcile_library' && result?.operations) {
    const ops = result.operations as Record<string, number>
    return `收敛 ${ops.done ?? 0} · 补偿 ${ops.compensated ?? 0} · 缺失 ${result.missing ?? 0}`
  }
  if (job.type === 'purge_trash' && result?.purged != null) {
    return `永久删除 ${result.purged} 项（候选 ${result.candidates ?? 0}）`
  }
  if (typeof payload.target === 'string') return payload.target
  if (payload.source_id != null) return sourceName(payload.source_id) ?? `来源 #${payload.source_id}`
  // 触发方式已经在「来源 / 对象」列里，这里不重复
  return '-'
}

/** 来源/对象列：谁触发的、作用在哪个目录上，一眼可见，不用展开。 */
function sourceOf(job: Job, sourceName: (id?: unknown) => string | undefined): string {
  const payload = job.payload ?? {}
  const where =
    payload.source_id != null
      ? sourceName(payload.source_id) ?? `来源 #${payload.source_id}`
      : payload.target === 'inbox'
        ? '待整理'
        : null
  const trigger = typeof payload.trigger === 'string' ? TRIGGER_LABELS[payload.trigger] ?? payload.trigger : null
  if (where && trigger) return `${where} · ${trigger}`
  return where ?? trigger ?? '系统'
}

const TRIGGER_LABELS: Record<string, string> = {
  schedule: '定时',
  watch: '实时监控',
  manual: '手动',
  api: '接口',
}

/** 内容列：整理类直接展示 前 → 后，其它类型给一句摘要。 */
function Summary({ job, sourceName }: { job: Job; sourceName: (id?: unknown) => string | undefined }) {
  if (job.before || job.after) {
    return (
      <span className="flex min-w-0 items-center gap-1.5 font-mono text-[12px] leading-4">
        <span className="truncate text-muted" title={displayPath(job.before)}>
          {shortDisplayPath(job.before, 2)}
        </span>
        <ArrowRight className="h-2.5 w-2.5 shrink-0 text-muted/50" />
        <span className="truncate text-ink/80" title={displayPath(job.after)}>
          {shortDisplayPath(job.after, 2)}
        </span>
      </span>
    )
  }
  return <span className="line-clamp-2 block text-[12px] leading-4 text-muted">{summaryOf(job, sourceName)}</span>
}

function OpDetail({
  job,
  busy,
  onRun,
  onCancel,
}: {
  job: Job
  busy: boolean
  onRun: () => void
  onCancel: () => void
}) {
  return (
    <div className="space-y-1.5 text-[12px]">
      <DetailLine label="参数" value={JSON.stringify(job.payload ?? {})} />
      {job.result && <DetailLine label="结果" value={JSON.stringify(job.result)} />}
      {job.error && (
        <div className="flex gap-2">
          <span className="w-10 shrink-0 text-muted">错误</span>
          <span className="whitespace-pre-wrap break-all text-err">{job.error}</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-muted">
        <span className="inline-flex items-center gap-1">
          <UserIcon className="h-2.5 w-2.5" />
          {job.created_by ? `用户 #${job.created_by}` : '系统'}
        </span>
        <span>尝试 {job.attempts}/{job.max_attempts}</span>
        {job.claimed_by && <span className="font-mono">worker {job.claimed_by}</span>}
        <span>开始 {formatTime(job.started_at)}</span>
        <span>结束 {formatTime(job.finished_at)}</span>
        {job.finished_at && <span>（{relativeTime(job.finished_at)}）</span>}
      </div>
      {job.operations.length > 0 && (
        <div className="space-y-0.5 pt-0.5">
          {job.operations.map((op) => (
            <div key={op.id} className="flex flex-wrap items-center gap-1.5 font-mono text-[12px] text-muted">
              <span className="text-ink/70">{op.action}</span>
              <span>{shortDisplayPath(op.before?.path, 2)}</span>
              <ArrowRight className="h-2.5 w-2.5" />
              <span className="text-ink/80">{shortDisplayPath(op.after?.path, 2)}</span>
              <span className="text-muted/70">{op.status}</span>
            </div>
          ))}
        </div>
      )}
      {(job.status === 'pending' || job.status === 'running') && (
        <div className="flex items-center gap-1.5 pt-1">
          {job.status === 'pending' && (
            <Button size="xs" variant="secondary" onClick={onRun} loading={busy}>
              <Play className="h-3 w-3" /> 立即执行
            </Button>
          )}
          <Button size="xs" variant="ghost" onClick={onCancel} loading={busy}>
            <Square className="h-3 w-3" /> 取消
          </Button>
        </div>
      )}
    </div>
  )
}

function DetailLine({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex gap-2">
      <span className="w-10 shrink-0 text-muted">{label}</span>
      <span className="min-w-0 break-all font-mono text-[12px] text-ink/80">{value}</span>
    </div>
  )
}



/* ---------------- 系统日志 ---------------- */

function SystemLogs({ onToast }: { onToast: (text: string, tone?: 'ok' | 'err') => void }) {
  const [items, setItems] = useState<SystemLog[]>([])
  const [level, setLevel] = useState('')
  const [follow, setFollow] = useState(true)
  const [loading, setLoading] = useState(true)
  const seqRef = useRef<number>(0)
  const scrollRef = useRef<HTMLDivElement | null>(null)

  const load = useCallback(
    async (append: boolean) => {
      try {
        const params = new URLSearchParams({ limit: '300' })
        if (level) params.set('level', level)
        if (append && seqRef.current) params.set('after', String(seqRef.current))
        const result = await api.get<{ items: SystemLog[]; sequence: number }>(`/system/logs?${params}`)
        setItems((current) => {
          const merged = append ? [...current, ...result.items] : result.items
          return merged.slice(-600)
        })
        seqRef.current = result.sequence
      } catch (error) {
        if (!append) onToast(error instanceof Error ? error.message : '加载失败', 'err')
      } finally {
        setLoading(false)
      }
    },
    [level, onToast],
  )

  useEffect(() => {
    seqRef.current = 0
    void load(false)
  }, [load])

  useEffect(() => {
    if (!follow) return
    const timer = window.setInterval(() => void load(true), 3000)
    return () => window.clearInterval(timer)
  }, [follow, load])

  useEffect(() => {
    const node = scrollRef.current
    if (node && follow) node.scrollTop = node.scrollHeight
  }, [items, follow])

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Segmented
          value={level}
          onChange={setLevel}
          options={[
            { value: '', label: '全部' },
            { value: 'INFO', label: 'INFO' },
            { value: 'WARNING', label: 'WARN' },
            { value: 'ERROR', label: 'ERROR' },
          ]}
        />
        <div className="ml-auto flex items-center gap-1.5">
          <Button size="sm" variant={follow ? 'secondary' : 'ghost'} onClick={() => setFollow((v) => !v)}>
            {follow ? '实时跟随中' : '已暂停'}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => void load(false)}>
            <RefreshCw className="h-3.5 w-3.5" /> 刷新
          </Button>
        </div>
      </div>

      <div className="card overflow-hidden">
        {loading ? (
          <div className="grid place-items-center py-20">
            <Spinner />
          </div>
        ) : items.length === 0 ? (
          <EmptyState icon={<Clock className="h-5 w-5" />} title="暂无系统日志" hint="服务运行时的告警与错误会出现在这里。" />
        ) : (
          <div ref={scrollRef} className="max-h-[calc(100vh-260px)] overflow-y-auto font-mono text-[12px]">
            {items.map((item, index) => {
              const tone = LEVEL_TONE[item.level] ?? 'neutral'
              return (
                <div
                  key={`${item.seq}-${index}`}
                  className="flex items-start gap-2 border-b border-line/40 px-3 py-1 last:border-0 hover:bg-elevated/40"
                >
                  <span className="w-[70px] shrink-0 text-muted/80">{clockOf(item.time)}</span>
                  <span
                    className={cn(
                      'w-[56px] shrink-0',
                      tone === 'ok' && 'text-ok',
                      tone === 'warn' && 'text-warn',
                      tone === 'err' && 'text-err',
                      tone === 'neutral' && 'text-muted',
                    )}
                  >
                    {item.level}
                  </span>
                  <span className="w-[180px] shrink-0 truncate text-muted/70" title={item.logger}>
                    {item.logger}
                  </span>
                  <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-ink/85">{item.message}</span>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}