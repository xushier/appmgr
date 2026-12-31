import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  ArrowLeft,
  Copy,
  Download,
  ExternalLink,
  FileArchive,
  FolderInput,
  Link2,
  Pencil,
  RefreshCw,
  Share2,
  Sparkles,
  Trash2,
  Wand2,
} from 'lucide-react'
import { api, downloadUrl } from '@/lib/api'
import { useAccent } from '@/lib/accent'
import {
  CATEGORY_LABELS,
  PLATFORM_LABELS,
  type AppDetail as AppDetailType,
  type Artifact,
  type RelatedApp,
} from '@/lib/types'
import { cn, copyText, displayPath, formatSize, relativeTime } from '@/lib/utils'
import { AppCard } from '@/components/AppCard'
import { AppIcon } from '@/components/AppIcon'
import { PlatformIcon, PlatformIcons } from '@/components/PlatformIcon'
import { Combobox, MultiCombobox } from '@/components/Combobox'
import { Badge, Button, Dialog, EmptyState, Field, Input, Segmented, Spinner, useToast } from '@/components/ui'

const CATEGORY_ORDER = [
  'official_installer',
  'official_portable',
  'third_party_portable',
  'cracked',
  'plugin',
  'skin',
  'auxiliary',
  'other',
]

type DialogState =
  | { type: 'preview'; artifact: Artifact; directory: string; filename: string }
  | { type: 'share'; artifact: Artifact }
  | { type: 'edit-app' }
  | { type: 'remove'; artifact: Artifact }
  | null

export function AppDetailPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const { push } = useToast()

  const [app, setApp] = useState<AppDetailType | null>(null)
  const [related, setRelated] = useState<RelatedApp[]>([])
  const [loading, setLoading] = useState(true)
  const [dialog, setDialog] = useState<DialogState>(null)
  const [pending, setPending] = useState<string | null>(null)
  const [tab, setTab] = useState<string>('all')
  const [platformFilter, setPlatformFilter] = useState<string>('')
  // 注意：所有 Hook 必须在提前 return 之前调用，否则切换 loading → 内容时
  // React 会报 "Rendered more hooks than during the previous render"(#310)。
  const accent = useAccent(app ?? { id: 0, name: '', icon_path: null })

  const load = useCallback(async () => {
    if (!id) return
    setLoading(true)
    try {
      const [detail, rel] = await Promise.all([
        api.get<AppDetailType>(`/apps/${id}`),
        api.get<{ items: RelatedApp[] }>(`/apps/${id}/related`).catch(() => ({ items: [] })),
      ])
      setApp(detail)
      setRelated(rel.items ?? [])
    } catch (error) {
      push(error instanceof Error ? error.message : '加载失败', 'err')
      navigate('/')
    } finally {
      setLoading(false)
    }
  }, [id, push, navigate])

  useEffect(() => {
    void load()
  }, [load])

  const groups = useMemo(() => {
    if (!app) return []
    const list = CATEGORY_ORDER.map((category) => ({
      category,
      label: CATEGORY_LABELS[category] ?? category,
      items: app.artifacts.filter((item) => item.category === category),
    })).filter((group) => group.items.length > 0)
    const others = app.artifacts.filter((item) => !CATEGORY_ORDER.includes(item.category))
    if (others.length > 0) list.push({ category: 'other', label: '其他', items: others })
    return list
  }, [app])

  useEffect(() => {
    if (tab === 'all' || groups.length === 0) return
    if (!groups.some((group) => group.category === tab)) setTab('all')
  }, [groups, tab])

  // 当前类别下可见的文件（不含平台筛选）
  const currentArtifacts = useMemo(() => {
    if (!app) return []
    if (tab === 'all') return app.artifacts
    return groups.find((group) => group.category === tab)?.items ?? []
  }, [app, groups, tab])

  // 当前类别下各平台的文件数，用于文件区的平台快速筛选
  const filePlatforms = useMemo(() => {
    const counts = new Map<string, number>()
    for (const item of currentArtifacts) {
      if (!item.platform) continue
      counts.set(item.platform, (counts.get(item.platform) ?? 0) + 1)
    }
    return counts
  }, [currentArtifacts])

  // 切换类别时清掉平台筛选，避免筛出一片空白
  useEffect(() => {
    setPlatformFilter('')
  }, [tab])

  const platforms = useMemo(
    () => Array.from(new Set((app?.artifacts ?? []).map((item) => item.platform).filter(Boolean))) as string[],
    [app],
  )
  const archs = useMemo(
    () => Array.from(new Set((app?.artifacts ?? []).map((item) => item.arch).filter(Boolean))) as string[],
    [app],
  )
  const totalSize = useMemo(
    () => (app?.artifacts ?? []).reduce((sum, item) => sum + (item.file?.size ?? 0), 0),
    [app],
  )

  async function runJob(path: string, artifact: Artifact, label: string) {
    setPending(`${label}-${artifact.id}`)
    try {
      const result = await api.post<{ job_id: number }>(path)
      push(`${label}已入队（任务 #${result.job_id}）`, 'ok')
      window.setTimeout(() => void load(), 1500)
    } catch (error) {
      push(error instanceof Error ? error.message : '操作失败', 'err')
    } finally {
      setPending(null)
    }
  }

  async function openPreview(artifact: Artifact) {
    setPending(`preview-${artifact.id}`)
    try {
      const preview = await api.post<{ directory: string; filename: string }>(
        `/artifacts/${artifact.id}/naming-preview`,
      )
      setDialog({ type: 'preview', artifact, ...preview })
    } catch (error) {
      push(error instanceof Error ? error.message : '无法生成预览', 'err')
    } finally {
      setPending(null)
    }
  }

  if (loading) {
    return (
      <div className="grid w-full place-items-center py-24">
        <Spinner />
      </div>
    )
  }
  if (!app) {
    return (
      <div className="w-full py-24">
        <EmptyState title="应用不存在或不可见" />
      </div>
    )
  }

  const platformText = platforms.map((item) => PLATFORM_LABELS[item] ?? item).join(' / ') || '—'
  const current = currentArtifacts
  const visibleFiles = platformFilter ? current.filter((item) => item.platform === platformFilter) : current

  return (
    <div className="w-full pb-2">
      <button
        type="button"
        onClick={() => {
          // 有应用内历史就后退：回到原来的列表位置（含筛选/页码/滚动）
          const idx = (window.history.state as { idx?: number } | null)?.idx ?? 0
          if (idx > 0) navigate(-1)
          else navigate('/')
        }}
        className="inline-flex w-fit items-center gap-1.5 rounded-sm text-xs text-muted transition hover:text-ink"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> 返回应用库
      </button>

      {/* ---------------- 头部：图标取色左→右渐变；图标/文字放大并纵向居中；操作在右 ---------------- */}
      <header
        className="card relative mt-3 overflow-hidden"
        style={{
          backgroundImage: `linear-gradient(90deg, ${accent.tint} 0%, ${accent.soft} 42%, transparent 78%)`,
        }}
      >
        <div className="relative flex flex-col gap-4 p-4 sm:p-5 lg:flex-row lg:items-center lg:gap-6">
          <AppIcon app={app} size="xl" />

          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
              <h1 className="min-w-0 truncate text-2xl font-semibold leading-8 tracking-tight sm:text-3xl">
                {app.name}
              </h1>
              {app.latest_version_label ? (
                <span
                  className="num shrink-0 rounded-md px-2 text-[13px] leading-[22px]"
                  style={{
                    background: accent.tint,
                    color: accent.text,
                    boxShadow: `inset 0 0 0 1px ${accent.edge}`,
                  }}
                >
                  v{app.latest_version_label}
                </span>
              ) : null}
              {app.low_confidence_count > 0 ? <Badge tone="warn">待确认</Badge> : null}
            </div>
            <p className="mt-1 truncate text-[14px] text-muted">
              {app.developer || '未知开发者'}
              {app.app_group ? ` · ${app.app_group}` : ''}
            </p>
            {app.tags.length > 0 ? (
              <div className="mt-2 flex flex-wrap gap-1">
                {app.tags.map((name) => (
                  <Link
                    key={name}
                    to={`/?tag=${encodeURIComponent(name)}`}
                    className="rounded-full px-2.5 text-[12.5px] leading-[20px] transition hover:brightness-110"
                    style={{ background: accent.tint, color: accent.text }}
                  >
                    {name}
                  </Link>
                ))}
              </div>
            ) : null}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-1.5 lg:flex-col lg:items-stretch">
            <Button size="sm" variant="primary" onClick={() => setDialog({ type: 'edit-app' })}>
              <Pencil className="h-3.5 w-3.5" /> 编辑资料
            </Button>
            <Button size="sm" variant="secondary" onClick={() => void load()}>
              <RefreshCw className="h-3.5 w-3.5" /> 刷新
            </Button>
          </div>
        </div>

        <dl className="relative grid grid-cols-2 gap-y-3 border-t border-line/60 px-4 py-3.5 sm:grid-cols-3 sm:px-5 lg:grid-cols-6 lg:[&>div+div]:border-l lg:[&>div+div]:border-line/60 lg:[&>div+div]:pl-5">
          <InfoCell label="当前版本" value={app.latest_version_label || '—'} />
          <InfoCell
            label="支持平台"
            value={<PlatformIcons platforms={platforms} size="md" className="text-ink" />}
            title={platformText}
          />
          <InfoCell label="架构" value={archs.join(' / ') || '—'} />
          <InfoCell label="分类" value={app.app_group || '未分类'} />
          <InfoCell label="文件" value={`${app.artifacts.length} 个 · ${formatSize(totalSize)}`} />
          <InfoCell label="更新时间" value={relativeTime(app.updated_at)} />
        </dl>

        {app.note ? (
          <div className="relative border-t border-line/70 px-4 py-2.5 sm:px-5">
            <dt className="text-xs text-muted">备注</dt>
            <dd className="mt-0.5 whitespace-pre-line text-[14px] leading-6">{app.note}</dd>
          </div>
        ) : null}
      </header>

      {/* ---------------- 文件（类别 tabs + 平台筛选 + 列表） ---------------- */}
      <section className="mt-5">
        <div className="mb-2.5 flex flex-wrap items-center gap-x-3 gap-y-2">
          <h2 className="text-sm font-semibold tracking-tight">文件</h2>
          {groups.length > 1 ? (
            <Segmented
              size="sm"
              scroll
              className="max-w-full"
              options={[
                { value: 'all', label: '全部', count: app.artifacts.length },
                ...groups.map((group) => ({
                  value: group.category,
                  label: group.label,
                  count: group.items.length,
                })),
              ]}
              value={tab}
              onChange={setTab}
              label="文件类别"
            />
          ) : (
            <span className="num text-xs text-muted">
              {groups.length === 1 ? `${groups[0].label} · ` : ''}共 {app.artifacts.length} 个
            </span>
          )}

          {filePlatforms.size > 1 ? (
            <div className="ml-auto flex min-w-0 items-center gap-1.5">
              <span className="hidden shrink-0 text-[12px] text-muted sm:inline">平台</span>
              <Segmented
                size="xs"
                scroll
                className="max-w-full"
                options={[
                  { value: '', label: '全部', count: current.length },
                  ...Array.from(filePlatforms.entries()).map(([platform, count]) => ({
                    value: platform,
                    label: (
                      <span className="inline-flex items-center gap-1">
                        <PlatformIcon platform={platform} size="xs" />
                        {PLATFORM_LABELS[platform] ?? platform}
                      </span>
                    ),
                    title: `${PLATFORM_LABELS[platform] ?? platform} · ${count} 个文件`,
                    count,
                  })),
                ]}
                value={platformFilter}
                onChange={setPlatformFilter}
                label="文件平台筛选"
              />
            </div>
          ) : null}
        </div>

        {groups.length === 0 ? (
          <div className="card px-3.5 py-5 text-sm text-muted">暂无可下载的文件或链接。</div>
        ) : visibleFiles.length === 0 ? (
          <div className="card flex flex-wrap items-center justify-between gap-2 px-3.5 py-4 text-sm text-muted">
            <span>当前筛选下没有文件。</span>
            <Button size="sm" variant="secondary" onClick={() => setPlatformFilter('')}>
              清除平台筛选
            </Button>
          </div>
        ) : (
          <div className="card overflow-hidden">
            <div className="divide-y divide-line/70">
              {visibleFiles.map((artifact) => (
                <ArtifactRow
                  key={artifact.id}
                  artifact={artifact}
                  pending={pending}
                  onPreview={() => void openPreview(artifact)}
                  onRename={() => void runJob(`/artifacts/${artifact.id}/rename`, artifact, '重命名')}
                  onOrganize={() => void runJob(`/artifacts/${artifact.id}/organize`, artifact, '整理')}
                  onShare={() => setDialog({ type: 'share', artifact })}
                  onRemove={() => void setDialog({ type: 'remove', artifact })}
                />
              ))}
            </div>
          </div>
        )}
      </section>

      {/* ---------------- 相关推荐（卡片与列表页一致） ---------------- */}
      {related.length > 0 ? (
        <section className="mt-5">
          <h2 className="mb-2 text-sm font-semibold tracking-tight">相关推荐</h2>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
            {related.map((item) => (
              <AppCard key={item.id} app={item} reason={item.reason} />
            ))}
          </div>
        </section>
      ) : null}

      {/* ---------------- 弹窗 ---------------- */}
      <Dialog
        open={dialog?.type === 'preview'}
        onClose={() => setDialog(null)}
        title="命名预览"
        description="按当前模板计算的目标位置，仅预览，不会改动文件。"
        footer={<Button onClick={() => setDialog(null)}>关闭</Button>}
      >
        {dialog?.type === 'preview' ? (
          <div className="space-y-2.5">
            <KV label="目标目录" value={displayPath(dialog.directory)} />
            <KV label="目标文件名" value={dialog.filename} />
            <KV label="当前位置" value={displayPath(dialog.artifact.file?.path)} muted />
          </div>
        ) : null}
      </Dialog>

      <ShareDialog artifact={dialog?.type === 'share' ? dialog.artifact : null} onClose={() => setDialog(null)} />

      <EditAppDialog
        app={app}
        open={dialog?.type === 'edit-app'}
        onClose={() => setDialog(null)}
        onSaved={() => {
          setDialog(null)
          void load()
        }}
      />

      <Dialog
        open={dialog?.type === 'remove'}
        onClose={() => setDialog(null)}
        title="移入回收站？"
        description="文件会移动到回收站，可随时恢复。"
        footer={
          <>
            <Button variant="secondary" onClick={() => setDialog(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              onClick={async () => {
                if (dialog?.type !== 'remove') return
                try {
                  await api.del(`/artifacts/${dialog.artifact.id}`)
                  push('已移入回收站', 'ok')
                  setDialog(null)
                  void load()
                } catch (error) {
                  push(error instanceof Error ? error.message : '操作失败', 'err')
                }
              }}
            >
              确认移入
            </Button>
          </>
        }
      >
        {dialog?.type === 'remove' ? (
          <p className="break-all text-[13px] text-muted">{dialog.artifact.display_name}</p>
        ) : null}
      </Dialog>
    </div>
  )
}

function InfoCell({ label, value, title }: { label: string; value: ReactNode; title?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="mt-0.5 truncate text-sm font-medium" title={title}>
        {value}
      </dd>
    </div>
  )
}

function KV({ label, value, muted }: { label: string; value: string; muted?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-3 text-[13px]">
      <span className="shrink-0 text-muted">{label}</span>
      <span className={cn('min-w-0 break-all text-right font-mono text-[12.5px]', muted && 'text-muted/70')}>
        {value}
      </span>
    </div>
  )
}

function ArtifactRow({
  artifact,
  pending,
  onPreview,
  onRename,
  onOrganize,
  onShare,
  onRemove,
}: {
  artifact: Artifact
  pending: string | null
  onPreview: () => void
  onRename: () => void
  onOrganize: () => void
  onShare: () => void
  onRemove: () => void
}) {
  const isLink = artifact.entry_type === 'link'
  const title =
    artifact.display_name || artifact.item_name || (isLink ? artifact.source_url : null) || '未命名文件'
  const busyRename = pending === `重命名-${artifact.id}`
  const busyOrganize = pending === `整理-${artifact.id}`
  const busyPreview = pending === `preview-${artifact.id}`

  return (
    <article className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3.5 py-2.5 transition hover:bg-elevated/40">
      <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg border border-line/60 bg-elevated text-muted">
        {isLink ? <Link2 className="h-4 w-4" /> : <FileArchive className="h-4 w-4" />}
      </span>

      <div className="min-w-0 flex-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <p className="min-w-0 max-w-full truncate text-[14px] font-medium" title={title}>
            {title}
          </p>
          <span className="rounded border border-line/60 px-1.5 text-[12px] leading-[19px] text-muted">
            {CATEGORY_LABELS[artifact.category] ?? artifact.category}
          </span>
          {artifact.naming_dirty ? (
            <span className="rounded bg-warn/10 px-1.5 text-[12px] leading-[19px] text-warn">待重命名</span>
          ) : null}
          {artifact.status === 'missing' ? (
            <span className="rounded bg-err/10 px-1.5 text-[12px] leading-[19px] text-err">文件缺失</span>
          ) : null}
          {artifact.confidence < 0.6 ? (
            <span className="rounded bg-elevated px-1.5 text-[12px] leading-[19px] text-muted">待确认</span>
          ) : null}
          {artifact.from_inbox ? (
            <span className="rounded bg-accent/10 px-1.5 text-[12px] leading-[19px] text-accent">来自待整理</span>
          ) : null}
          {[artifact.origin, artifact.credit, artifact.variant].filter(Boolean).map((value) => (
            <span
              key={value as string}
              className="max-w-full truncate rounded bg-elevated px-1.5 text-[12px] leading-[19px] text-muted"
            >
              {value}
            </span>
          ))}
        </div>

        <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[12px] text-muted">
          {artifact.platform ? (
            <span className="inline-flex items-center gap-1">
              <PlatformIcon platform={artifact.platform} size="xs" />
              {PLATFORM_LABELS[artifact.platform] ?? artifact.platform}
            </span>
          ) : null}
          {artifact.arch ? <span>{artifact.arch}</span> : null}
          {artifact.file ? <span className="num">{formatSize(artifact.file.size)}</span> : null}
          {artifact.version_label ? <span className="num">v{artifact.version_label}</span> : null}
          {artifact.file ? (
            <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-muted/75" title={displayPath(artifact.file.path)}>
              {displayPath(artifact.file.path)}
            </span>
          ) : artifact.note ? (
            <span className="min-w-0 flex-1 truncate" title={artifact.note}>
              {artifact.note}
            </span>
          ) : null}
        </div>
        {artifact.note && artifact.file ? (
          <p className="mt-0.5 truncate text-[12px] text-muted/80" title={artifact.note}>
            {artifact.note}
          </p>
        ) : null}
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-1">
        {!isLink && artifact.file ? (
          <Button size="xs" variant="primary" onClick={() => window.open(downloadUrl(artifact.id), '_blank')}>
            <Download className="h-3 w-3" /> 下载
          </Button>
        ) : null}
        {isLink && artifact.source_url ? (
          <Button size="xs" variant="primary" onClick={() => window.open(artifact.source_url ?? '', '_blank')}>
            <ExternalLink className="h-3 w-3" /> 打开
          </Button>
        ) : null}
        <Button size="xs" variant="secondary" onClick={onPreview} loading={busyPreview} title="命名预览">
          {!busyPreview ? <Wand2 className="h-3 w-3" /> : null} 命名
        </Button>
        <Button size="xs" variant="secondary" onClick={onRename} loading={busyRename} title="按模板重命名">
          {!busyRename ? <Pencil className="h-3 w-3" /> : null} 重命名
        </Button>
        <Button size="xs" variant="secondary" onClick={onOrganize} loading={busyOrganize} title="整理到软件库">
          {!busyOrganize ? <FolderInput className="h-3 w-3" /> : null} 整理
        </Button>
        {!isLink ? (
          <Button size="xs" variant="ghost" onClick={onShare} title="创建分享" aria-label="创建分享">
            <Share2 className="h-3.5 w-3.5" />
          </Button>
        ) : null}
        <Button size="xs" variant="ghost" onClick={onRemove} title="移入回收站" aria-label="移入回收站">
          <Trash2 className="h-3.5 w-3.5" />
        </Button>
      </div>
    </article>
  )
}

function ShareDialog({ artifact, onClose }: { artifact: Artifact | null; onClose: () => void }) {
  const { push } = useToast()
  const [password, setPassword] = useState('')
  const [hours, setHours] = useState('168')
  const [maxDownloads, setMaxDownloads] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<string | null>(null)

  useEffect(() => {
    if (!artifact) {
      setPassword('')
      setHours('168')
      setMaxDownloads('')
      setResult(null)
    }
  }, [artifact])

  async function create() {
    if (!artifact) return
    setBusy(true)
    try {
      const created = await api.post<{ token: string }>('/shares', {
        artifact_id: artifact.id,
        password: password || null,
        expires_in_hours: Number(hours) || null,
        max_downloads: maxDownloads ? Number(maxDownloads) : null,
      })
      setResult(`${window.location.origin}/share/${created.token}`)
      push('分享链接已创建', 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : '创建失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={Boolean(artifact)}
      onClose={onClose}
      title="创建分享链接"
      description={artifact?.display_name ?? ''}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            关闭
          </Button>
          <Button variant="primary" onClick={() => void create()} loading={busy} disabled={Boolean(result)}>
            创建链接
          </Button>
        </>
      }
    >
      {result ? (
        <div className="space-y-2">
          <p className="text-[13px] text-muted">复制下面链接即可分享：</p>
          <div className="flex items-center gap-2">
            <code className="min-w-0 flex-1 break-all rounded-lg border border-line bg-elevated px-2 py-1.5 font-mono text-[12px]">
              {result}
            </code>
            <Button size="sm" variant="secondary" onClick={() => void copyText(result).then(() => push('已复制', 'ok'))}>
              <Copy className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          <Field label="访问口令（可选）">
            <Input value={password} onChange={(event) => setPassword(event.target.value)} placeholder="留空则无需口令" />
          </Field>
          <Field label="有效期">
            <Segmented
              size="sm"
              full
              value={hours}
              onChange={setHours}
              options={[
                { value: '24', label: '1 天' },
                { value: '168', label: '7 天' },
                { value: '720', label: '30 天' },
                { value: '0', label: '永久' },
              ]}
            />
          </Field>
          <Field label="下载次数上限（可选）">
            <Input
              type="number"
              value={maxDownloads}
              onChange={(event) => setMaxDownloads(event.target.value)}
              placeholder="留空表示不限"
            />
          </Field>
        </div>
      )}
    </Dialog>
  )
}

function EditAppDialog({
  app,
  open,
  onClose,
  onSaved,
}: {
  app: AppDetailType
  open: boolean
  onClose: () => void
  onSaved: () => void
}) {
  const { push } = useToast()
  const [name, setName] = useState(app.name)
  const [developer, setDeveloper] = useState(app.developer ?? '')
  const [group, setGroup] = useState(app.app_group ?? '')
  const [note, setNote] = useState(app.note ?? '')
  const [tags, setTags] = useState<string[]>(app.tags)
  const [busy, setBusy] = useState(false)
  const [aiBusy, setAiBusy] = useState(false)
  const [suggestion, setSuggestion] = useState<{ category: string | null; tags: string[] } | null>(null)
  const [taxonomy, setTaxonomy] = useState<{ categories: string[]; tags: string[]; developers: string[] }>({
    categories: [],
    tags: [],
    developers: [],
  })

  useEffect(() => {
    if (!open) return
    setName(app.name)
    setDeveloper(app.developer ?? '')
    setGroup(app.app_group ?? '')
    setNote(app.note ?? '')
    setTags(app.tags)
    setSuggestion(null)
    api
      .get<{ categories: string[]; tags: { value: string }[]; developers: string[] }>('/meta/taxonomy')
      .then((result) =>
        setTaxonomy({
          categories: result.categories ?? [],
          tags: (result.tags ?? []).map((item) => item.value),
          developers: result.developers ?? [],
        }),
      )
      .catch(() => undefined)
  }, [open, app])

  async function runAi() {
    setAiBusy(true)
    try {
      const result = await api.post<{ category: string | null; tags: string[] }>(`/apps/${app.id}/ai-classify`)
      setSuggestion({ category: result.category, tags: result.tags ?? [] })
      push(`AI 给出分类「${result.category ?? '—'}」和 ${(result.tags ?? []).length} 个标签`, 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : 'AI 识别失败', 'err')
    } finally {
      setAiBusy(false)
    }
  }

  function applySuggestionTag(tag: string) {
    if (tags.includes(tag) || tags.length >= 3) return
    setTags([...tags, tag])
  }

  async function save() {
    setBusy(true)
    try {
      await api.patch(`/apps/${app.id}`, {
        name,
        developer: developer || null,
        app_group: group || null,
        note: note || null,
        tags,
      })
      push('已保存', 'ok')
      onSaved()
    } catch (error) {
      push(error instanceof Error ? error.message : '保存失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  const categoryOptions = Array.from(
    new Set([...(group ? [group] : []), ...taxonomy.categories]),
  )
  const tagOptions = Array.from(new Set([...taxonomy.tags, ...tags]))

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="编辑资料"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" onClick={() => void save()} loading={busy}>
            保存
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label="名称">
          <Input value={name} onChange={(event) => setName(event.target.value)} />
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="开发商">
            <Combobox
              value={developer}
              onChange={setDeveloper}
              options={taxonomy.developers}
              placeholder="选择或输入开发商"
            />
          </Field>
          <Field label="分类">
            <Combobox
              value={group}
              onChange={setGroup}
              options={categoryOptions}
              placeholder="选择或输入分类"
            />
          </Field>
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="text-[12px] text-muted">标签（最多 3 个）</span>
            <Button size="xs" variant="secondary" onClick={() => void runAi()} loading={aiBusy} title="AI 识别分类与标签">
              <Sparkles className="h-3 w-3" /> AI 识别
            </Button>
          </div>
          <MultiCombobox
            values={tags}
            onChange={setTags}
            options={tagOptions}
            placeholder="选择或输入标签"
            max={3}
          />
          {suggestion ? (
            <div className="mt-2 space-y-1.5 rounded-lg border border-accent/30 bg-accent/5 p-2 text-[12.5px]">
              <p className="text-muted">AI 建议（点击采用）：</p>
              {suggestion.category ? (
                <div className="flex flex-wrap items-center gap-1">
                  <span className="text-muted">分类</span>
                  <button
                    type="button"
                    onClick={() => setGroup(suggestion.category ?? '')}
                    className={cn(
                      'rounded-full border px-2 leading-5 transition',
                      group === suggestion.category
                        ? 'border-accent bg-accent text-accent-ink'
                        : 'border-accent/40 text-accent hover:bg-accent/10',
                    )}
                  >
                    {suggestion.category}
                  </button>
                </div>
              ) : null}
              {suggestion.tags.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1">
                  <span className="text-muted">标签</span>
                  {suggestion.tags.map((tag) => {
                    const picked = tags.includes(tag)
                    return (
                      <button
                        key={tag}
                        type="button"
                        disabled={picked || tags.length >= 3}
                        onClick={() => applySuggestionTag(tag)}
                        className={cn(
                          'rounded-full border px-2 leading-5 transition',
                          picked
                            ? 'border-accent bg-accent text-accent-ink'
                            : 'border-accent/40 text-accent hover:bg-accent/10 disabled:opacity-40',
                        )}
                      >
                        {tag}
                      </button>
                    )
                  })}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        <Field label="备注" hint="会显示在软件详情的「软件信息」里，例如安装注意事项。">
          <textarea
            value={note}
            onChange={(event) => setNote(event.target.value)}
            rows={3}
            placeholder="可选"
            className="w-full resize-y rounded-lg border border-line bg-elevated px-2.5 py-2 text-[13px] outline-none focus:border-accent/60"
          />
        </Field>
      </div>
    </Dialog>
  )
}
