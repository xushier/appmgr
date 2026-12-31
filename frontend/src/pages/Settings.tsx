import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Database,
  Download,
  FolderPlus,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ScanLine,
  Sparkles,
  Trash2,
  UserPlus,
  Users,
  Wand2,
} from 'lucide-react'
import { api } from '@/lib/api'
import {
  type CurrentUser,
  type MetaOptions,
  type SettingsGroups,
  type Source,
  type StorageStatus,
} from '@/lib/types'
import { cn, formatSize, formatTime, relativeTime } from '@/lib/utils'
import { useUiPrefs } from '@/lib/prefs'
import { PageHeader } from '@/components/PageHeader'
import {
  Badge,
  Button,
  Dialog,
  Field,
  Input,
  Segmented,
  Spinner,
  SwitchField,
  Toggle,
  useToast,
} from '@/components/ui'

type TabKey = 'sources' | 'naming' | 'ai' | 'users' | 'ui' | 'system'

export function Settings() {
  const { push } = useToast()
  const [tab, setTabState] = useState<TabKey>(() => {
    const hash = window.location.hash.replace('#', '') as TabKey
    return ['sources', 'naming', 'ai', 'users', 'ui', 'system'].includes(hash) ? hash : 'sources'
  })
  const setTab = useCallback((next: TabKey) => {
    setTabState(next)
    window.history.replaceState(null, '', `#${next}`)
  }, [])

  useEffect(() => {
    const onHash = () => {
      const hash = window.location.hash.replace('#', '') as TabKey
      if (['sources', 'naming', 'ai', 'users', 'ui', 'system'].includes(hash)) setTabState(hash)
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const [storage, setStorage] = useState<StorageStatus | null>(null)
  const [sources, setSources] = useState<Source[]>([])
  const [meta, setMeta] = useState<MetaOptions | null>(null)
  const [settings, setSettings] = useState<SettingsGroups | null>(null)
  const [users, setUsers] = useState<CurrentUser[]>([])
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    try {
      const [storageData, sourceData, metaData, settingsData] = await Promise.all([
        api.get<StorageStatus>('/storage/status'),
        api.get<{ items: Source[] }>('/sources'),
        api.get<MetaOptions>('/meta/options'),
        api.get<{ groups: SettingsGroups; editable: boolean }>('/settings'),
      ])
      setStorage(storageData)
      setSources(sourceData.items)
      setMeta(metaData)
      setSettings(settingsData.groups)
      try {
        const userData = await api.get<{ items: CurrentUser[] }>('/users')
        setUsers(userData.items)
      } catch {
        setUsers([])
      }
    } catch (error) {
      push(error instanceof Error ? error.message : '加载设置失败', 'err')
    } finally {
      setLoading(false)
    }
  }, [push])

  useEffect(() => {
    void load()
  }, [load])

  if (loading || !storage || !settings) {
    return (
      <div className="card grid place-items-center py-24">
        <Spinner className="h-5 w-5" />
      </div>
    )
  }

  return (
    <div className="space-y-3">
      <PageHeader
        eyebrow="Settings · 偏好设置"
        title="设置"
        description="来源目录、命名模板、AI 识别、用户权限与界面偏好。"
      />
      <Segmented
        size="sm"
        scroll
        value={tab}
        onChange={setTab}
        options={[
          { value: 'sources', label: '来源', count: sources.length },
          { value: 'naming', label: '命名与整理' },
          { value: 'ai', label: 'AI 识别' },
          { value: 'users', label: '用户', count: users.length },
          { value: 'ui', label: '界面' },
          { value: 'system', label: '运行状态' },
        ]}
        className="max-w-full"
        label="设置分区"
      />

      {tab === 'sources' && <SourcesPanel sources={sources} onChanged={() => void load()} />}

      {tab === 'naming' && meta && (
        <NamingPanel meta={meta} onSaved={() => void load()} />
      )}

      {tab === 'ai' && <AiPanel initial={settings.ai} onSaved={(next) => setSettings({ ...settings, ai: next })} />}

      {tab === 'users' && <UsersPanel users={users} onChange={() => void load()} />}

      {tab === 'ui' && <UiPanel />}

      {tab === 'system' && (
        <SystemPanel
          storage={storage}
          settings={settings}
          sources={sources}
          onSaved={(next) => setSettings({ ...settings, ...next })}
          onRefresh={() => void load()}
        />
      )}
    </div>
  )
}

/* ---------------- 来源 ---------------- */

function SourcesPanel({ sources, onChanged }: { sources: Source[]; onChanged: () => void }) {
  return (
    <div className="space-y-2.5">
      <div className="flex items-center gap-2">
        <AddSourceDialog onAdded={onChanged} />
        <span className="text-[12px] text-muted">目录里已有的安装包，扫描后会进入资源库。</span>
      </div>

      {sources.length === 0 ? (
        <div className="card flex flex-col items-center gap-2 px-4 py-10 text-center">
          <FolderPlus className="h-5 w-5 text-muted" />
          <p className="text-[14px] font-medium">还没有来源</p>
          <p className="max-w-sm text-[12px] leading-relaxed text-muted">点左上角「添加来源」，填名称和路径就可以开始扫描。</p>
        </div>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2 2xl:grid-cols-3">
          {sources.map((source) => (
            <SourceCard key={source.id} source={source} onChanged={onChanged} />
          ))}
        </div>
      )}
    </div>
  )
}

function SourceCard({ source, onChanged }: { source: Source; onChanged: () => void }) {
  const { push } = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)

  const [interval, setInterval_] = useState(String(source.scan_interval_minutes || 30))
  const [stability, setStability] = useState(String(source.stability_seconds || 20))

  useEffect(() => {
    setInterval_(String(source.scan_interval_minutes || 30))
    setStability(String(source.stability_seconds || 20))
  }, [source.scan_interval_minutes, source.stability_seconds])

  async function patch(payload: Record<string, unknown>, label: string, key: string) {
    setBusy(key)
    try {
      await api.patch(`/sources/${source.id}`, payload)
      push(label, 'ok')
      onChanged()
    } catch (error) {
      push(error instanceof Error ? error.message : '保存失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  async function scan() {
    setBusy('scan')
    try {
      await api.post('/scan', { target: 'source_id', source_id: source.id })
      push(`「${source.name}」已加入扫描队列`, 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : '扫描失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  async function remove() {
    setBusy('delete')
    try {
      await api.del(`/sources/${source.id}`)
      push('已删除来源（文件未改动）', 'ok')
      setConfirmDelete(false)
      onChanged()
    } catch (error) {
      push(error instanceof Error ? error.message : '删除失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  const minutes = Math.min(10080, Math.max(1, Number(interval) || 30))
  const seconds = Math.min(3600, Math.max(0, Number(stability) || 20))

  return (
    <div className="card flex min-w-0 flex-col gap-2 p-2.5">
      <div className="flex min-w-0 items-center gap-1.5">
        <p className="min-w-0 shrink truncate text-[14px] font-medium" title={source.name}>
          {source.name}
        </p>
        <span
          className="min-w-0 shrink rounded-md bg-elevated px-1.5 font-mono text-[11.5px] leading-[17px] text-muted"
          title={source.path === '.' ? './' : source.path}
        >
          <span className="block max-w-[130px] truncate">{source.path === '.' ? './' : source.path}</span>
        </span>
      </div>

      <div className="flex flex-col gap-1.5 border-t border-line/60 pt-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[12px] text-muted">定时扫描</span>
          <SwitchField
            checked={source.auto_scan}
            onCheckedChange={(next) =>
              void patch(
                next ? { auto_scan: true, scan_interval_minutes: minutes } : { auto_scan: false },
                next ? `定时扫描：每 ${minutes} 分钟` : '已关闭定时扫描',
                'auto_scan',
              )
            }
            value={interval}
            onValueChange={setInterval_}
            onCommit={() => void patch({ scan_interval_minutes: minutes }, `定时扫描：每 ${minutes} 分钟`, 'auto_scan')}
            unit="分钟"
            min={1}
            max={10080}
            label="定时扫描"
          />
        </div>

        <div className="flex items-center justify-between gap-2">
          <span className="text-[12px] text-muted">实时监控</span>
          <SwitchField
            checked={source.watch_enabled}
            onCheckedChange={(next) =>
              void patch(
                next ? { watch_enabled: true, stability_seconds: seconds } : { watch_enabled: false },
                next ? `实时监控：写稳 ${seconds} 秒后入库` : '已关闭实时监控',
                'watch',
              )
            }
            value={stability}
            onValueChange={setStability}
            onCommit={() => void patch({ stability_seconds: seconds }, `实时监控：写稳 ${seconds} 秒后入库`, 'watch')}
            unit="秒"
            min={0}
            max={3600}
            label="实时监控"
          />
        </div>
      </div>

      <div className="mt-auto flex items-center justify-between gap-2 border-t border-line/60 pt-2">
        <Button size="xs" variant="secondary" loading={busy === 'scan'} onClick={() => void scan()}>
          <ScanLine className="h-3 w-3" /> 手动扫描
        </Button>
        <Button size="xs" variant="danger" onClick={() => setConfirmDelete(true)}>
          <Trash2 className="h-3.5 w-3.5" /> 删除
        </Button>
      </div>

      <Dialog open={confirmDelete} onClose={() => setConfirmDelete(false)} title="删除这个来源？">
        <p className="text-[13px] leading-relaxed text-muted">
          只会删除配置项，<span className="font-medium text-ink">{source.path === '.' ? './' : source.path}</span>
          里的文件一个都不会动；已入库的条目也会保留，可以重新添加同一路径继续用。
        </p>
        <div className="mt-4 flex justify-end gap-1.5">
          <Button variant="secondary" size="sm" onClick={() => setConfirmDelete(false)}>
            取消
          </Button>
          <Button variant="danger" size="sm" loading={busy === 'delete'} onClick={() => void remove()}>
            确认删除
          </Button>
        </div>
      </Dialog>
    </div>
  )
}

function AddSourceDialog({ onAdded }: { onAdded: () => void }) {
  const { push } = useToast()
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [path, setPath] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit() {
    setBusy(true)
    try {
      await api.post('/sources', {
        name: name || path,
        path: path || '.',
        auto_scan: true,
        scan_interval_minutes: 30,
      })
      push('来源已添加', 'ok')
      setOpen(false)
      setName('')
      setPath('')
      onAdded()
    } catch (error) {
      push(error instanceof Error ? error.message : '添加失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <Button size="sm" variant="primary" onClick={() => setOpen(true)}>
        <Plus className="h-3.5 w-3.5" /> 添加来源
      </Button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="添加来源目录"
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy} onClick={() => void submit()}>
              添加
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <Field label="名称">
            <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="软件同步目录" />
          </Field>
          <Field label="路径">
            <Input value={path} onChange={(event) => setPath(event.target.value)} placeholder="software" />
          </Field>
        </div>
      </Dialog>
    </>
  )
}

/* ---------------- 命名与整理 ---------------- */

function NamingPanel({ meta, onSaved }: { meta: MetaOptions; onSaved: () => void }) {
  const { push } = useToast()
  const [filename, setFilename] = useState<Record<string, string>>(meta.filename_templates)
  const [dir, setDir] = useState<Record<string, string>>(meta.dir_templates)
  const [appRoot, setAppRoot] = useState(meta.app_root_template)
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState<{
    directory: string
    filename: string
    warnings: string[]
  } | null>(null)
  const [sample, setSample] = useState('official_installer')

  useEffect(() => {
    setFilename(meta.filename_templates)
    setDir(meta.dir_templates)
    setAppRoot(meta.app_root_template)
  }, [meta])

  // 实时预览：模板一改就去后端套一遍（清洗规则在服务端，前端不重复实现）
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void api
        .post<{ directory: string; filename: string; warnings: string[] }>('/naming/preview', {
          category: sample,
          app_root_template: appRoot,
          filename_template: filename[sample] ?? '',
          dir_template: dir[sample] ?? '',
          // 与提示文字一致的示例：7-Zip 24.09 windows x64
          app: '7-Zip',
          app_group: '系统工具',
          developer: 'Igor Pavlov',
          version: '24.09',
          platform: 'windows',
          arch: 'x64',
          ext: sample === 'official_installer' || sample === 'cracked' ? 'exe' : 'exe',
        })
        .then(setPreview)
        .catch(() => setPreview(null))
    }, 260)
    return () => window.clearTimeout(timer)
  }, [appRoot, filename, dir, sample])

  const dirty = useMemo(
    () =>
      appRoot !== meta.app_root_template ||
      Object.entries(filename).some(([key, value]) => meta.filename_templates[key] !== value) ||
      Object.entries(dir).some(([key, value]) => meta.dir_templates[key] !== value),
    [filename, dir, appRoot, meta],
  )

  async function save() {
    setBusy(true)
    try {
      await api.put('/settings', {
        values: {
          naming: {
            filename_templates: filename,
            dir_templates: dir,
            app_root_template: appRoot,
            template_version: Date.now(),
          },
        },
      })
      push('模板已保存，已有文件会标记为「待重命名」', 'ok')
      onSaved()
    } catch (error) {
      push(error instanceof Error ? error.message : '保存失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  function reset() {
    setFilename(meta.template_defaults.filename_templates)
    setDir(meta.template_defaults.dir_templates)
    setAppRoot(meta.template_defaults.app_root_template)
  }

  return (
    <div className="space-y-2.5">
      <div className="card p-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] font-medium">占位符</span>
          <div className="flex min-w-0 flex-wrap gap-1">
            {meta.placeholders.map((item) => (
              <span key={item} className="rounded border border-line bg-elevated px-1.5 py-0.5 font-mono text-[11.5px] text-muted">
                {item}
              </span>
            ))}
          </div>
        </div>
        <div className="mt-2.5">
          <Field label="应用根目录模板">
            <Input value={appRoot} onChange={(event) => setAppRoot(event.target.value)} className="font-mono text-[13px]" />
          </Field>
        </div>
      </div>

      <div className="card min-w-0 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[13px] font-medium">实时预览</span>
          <Segmented
            size="xs"
            scroll
            value={sample}
            onChange={setSample}
            options={Object.keys(meta.filename_templates).map((key) => ({ value: key, label: key }))}
            label="预览用的类别"
          />
        </div>
        <p className="mt-1 text-[12px] text-muted">
          用一个示例应用（7-Zip · 24.09 · windows · x64）套用当前模板，改一个字就立刻变。
        </p>
        <div className="mt-2 space-y-1 rounded-lg border border-line/70 bg-elevated px-2.5 py-2 font-mono text-[12px]">
          <div className="flex min-w-0 gap-2">
            <span className="w-12 shrink-0 text-muted">目录</span>
            <span className="min-w-0 break-all text-ink/85">{preview?.directory ?? '—'}</span>
          </div>
          <div className="flex min-w-0 gap-2">
            <span className="w-12 shrink-0 text-muted">文件名</span>
            <span className="min-w-0 break-all text-ink/85">{preview?.filename ?? '—'}</span>
          </div>
        </div>
        {preview && preview.warnings.length > 0 && (
          <p className="mt-1.5 text-[12px] text-warn">{preview.warnings.join('；')}</p>
        )}
      </div>

      <div className="card overflow-hidden">
        <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
          <span className="text-[13px] font-medium">模板</span>
          <div className="flex items-center gap-1.5">
            <Button size="xs" variant="ghost" onClick={reset}>
              <RotateCcw className="h-3 w-3" /> 恢复默认
            </Button>
            <Button size="xs" variant="primary" loading={busy} disabled={!dirty} onClick={() => void save()}>
              <Save className="h-3 w-3" /> 保存
            </Button>
          </div>
        </div>

        <div className="divide-y divide-line/50">
          {Object.keys(filename).map((category) => (
            <div key={category} className="grid gap-1.5 px-3 py-2 sm:grid-cols-[86px_minmax(0,1fr)_minmax(0,1fr)] sm:items-center sm:gap-2">
              <span className="truncate text-[12px] text-muted" title={category}>
                {category}
              </span>
              <div className="min-w-0">
                <span className="mb-0.5 block text-[12px] font-medium tracking-wide text-muted">文件名</span>
                <Input
                  value={filename[category] ?? ''}
                  onChange={(event) => setFilename((prev) => ({ ...prev, [category]: event.target.value }))}
                  className="h-8 font-mono text-[12px]"
                  spellCheck={false}
                />
              </div>
              <div className="min-w-0">
                <span className="mb-0.5 block text-[12px] font-medium tracking-wide text-muted">子目录</span>
                <Input
                  value={dir[category] ?? ''}
                  onChange={(event) => setDir((prev) => ({ ...prev, [category]: event.target.value }))}
                  className="h-8 font-mono text-[12px]"
                  spellCheck={false}
                />
              </div>
            </div>
          ))}
        </div>
      </div>

      <p className="px-1 text-[12px] leading-relaxed text-muted/70">
        保存后，已有文件会被标记为「待重命名」，在应用详情里点「命名预览」可以看到新模板算出来的目标位置。
      </p>
    </div>
  )
}

/* ---------------- AI ---------------- */

function AiPanel({ initial, onSaved }: { initial: Record<string, unknown>; onSaved: (next: Record<string, unknown>) => void }) {
  const { push } = useToast()
  const [enabled, setEnabled] = useState(Boolean(initial.enabled))
  const [protocol, setProtocol] = useState(String(initial.protocol ?? 'openai'))
  const [baseUrl, setBaseUrl] = useState(String(initial.base_url ?? ''))
  const [model, setModel] = useState(String(initial.model ?? ''))
  const [apiKey, setApiKey] = useState('')
  const [useIcon, setUseIcon] = useState(Boolean(initial.use_icon))
  const [allowPrivate, setAllowPrivate] = useState(Boolean(initial.allow_private_network))
  const [autoClassify, setAutoClassify] = useState(initial.auto_classify !== false)
  const [timeout, setTimeout] = useState(String(initial.timeout ?? 60))
  const [models, setModels] = useState<{ id: string; label: string }[]>([])
  const [busy, setBusy] = useState(false)
  const [testing, setTesting] = useState(false)
  const [loadingModels, setLoadingModels] = useState(false)

  async function save() {
    setBusy(true)
    try {
      const payload: Record<string, unknown> = {
        enabled,
        protocol,
        base_url: baseUrl,
        model,
        use_icon: useIcon,
        allow_private_network: allowPrivate,
        auto_classify: autoClassify,
        timeout: Math.max(5, Math.min(300, Number(timeout) || 60)),
      }
      if (apiKey) payload.api_key = apiKey
      const result = await api.put<{ groups: SettingsGroups }>('/settings', { values: { ai: payload } })
      onSaved(result.groups.ai)
      setApiKey('')
      push('AI 设置已保存', 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : '保存失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  async function test() {
    setTesting(true)
    try {
      await api.post('/ai/test')
      push('连接正常', 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : '连接失败', 'err')
    } finally {
      setTesting(false)
    }
  }

  async function fetchModels() {
    setLoadingModels(true)
    try {
      const result = await api.post<{ models: { id: string; label: string }[]; count: number }>('/ai/models', {
        base_url: baseUrl || undefined,
        protocol,
        api_key: apiKey || undefined,
        allow_private_network: allowPrivate,
      })
      setModels(result.models)
      push(`读取到 ${result.count} 个模型`, result.count ? 'ok' : 'err')
    } catch (error) {
      push(error instanceof Error ? error.message : '读取模型失败', 'err')
    } finally {
      setLoadingModels(false)
    }
  }

  return (
    <div className="card p-3.5">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-[14px] font-medium">AI 识别</h3>
        <span className="flex items-center gap-2 text-[12px] text-muted">
          启用
          <Toggle checked={enabled} onChange={setEnabled} label="启用 AI" />
        </span>
      </div>
      <p className="mt-1 text-[12px] leading-relaxed text-muted">
        AI 只提供建议；密钥加密存储，接口返回时掩码。
      </p>

      <div className="mt-3">
        <span className="label">协议</span>
        <Segmented
          size="sm"
          value={protocol}
          onChange={(next) => {
            setProtocol(next)
            setModels([])
          }}
          options={[
            { value: 'openai', label: 'OpenAI 兼容' },
            { value: 'anthropic', label: 'Anthropic' },
          ]}
          full
          label="协议"
        />
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <Field label="Base URL" hint="私有网段需显式允许（SSRF 防护）">
          <Input value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder="https://api.openai.com/v1" />
        </Field>
        <Field label="API Key" hint={initial.api_key ? `当前：${String(initial.api_key)}（留空不修改）` : '尚未配置'}>
          <Input type="password" value={apiKey} onChange={(event) => setApiKey(event.target.value)} placeholder="sk-..." />
        </Field>
      </div>

      <div className="mt-3">
        <div className="mb-1 flex items-center justify-between gap-2">
          <span className="text-[12px] text-muted">模型</span>
          <Button size="xs" variant="ghost" loading={loadingModels} onClick={() => void fetchModels()}>
            <RefreshCw className="h-3 w-3" /> 读取模型列表
          </Button>
        </div>
        <div className="flex gap-2">
          <Input value={model} onChange={(event) => setModel(event.target.value)} placeholder="gpt-4o-mini" className="font-mono text-[12.5px]" />
          <label className="flex shrink-0 items-center gap-1.5 text-[12px] text-muted" title="等待模型响应的最长时间（秒）；连接超时固定 10 秒">
            超时
            <Input
              type="number"
              min={5}
              max={300}
              value={timeout}
              onChange={(event) => setTimeout(event.target.value)}
              className="w-[68px] text-center"
            />
            秒
          </label>
        </div>
        {models.length > 0 && (
          <div className="mt-1.5 max-h-32 overflow-y-auto">
            <Segmented
              size="xs"
              scroll
              value={model}
              onChange={setModel}
              options={models.slice(0, 60).map((item) => ({ value: item.id, label: item.id, title: item.label }))}
              className="max-w-full"
              label="模型列表"
            />
          </div>
        )}
      </div>

      <div className="mt-3 flex flex-wrap gap-4">
        <span className="flex items-center gap-2 text-[12px] text-muted">
          发送图标做视觉识别
          <Toggle checked={useIcon} onChange={setUseIcon} label="发送图标" />
        </span>
        <span className="flex items-center gap-2 text-[12px] text-muted">
          允许私有网段地址
          <Toggle checked={allowPrivate} onChange={setAllowPrivate} label="允许私有网段" />
        </span>
        <span
          className="flex items-center gap-2 text-[12px] text-muted"
          title="开启后，新入库且还没有分类/标签的软件会自动排一个 AI 分类任务，只补空位、不覆盖人工填写的内容"
        >
          新入库自动识别分类与标签
          <Toggle checked={autoClassify} onChange={setAutoClassify} label="自动 AI 分类" />
        </span>
      </div>

      <div className="mt-3.5 flex gap-2">
        <Button size="sm" variant="primary" loading={busy} onClick={() => void save()}>
          <Save className="h-3.5 w-3.5" /> 保存
        </Button>
        <Button size="sm" variant="secondary" loading={testing} onClick={() => void test()}>
          测试连接
        </Button>
      </div>
    </div>
  )
}

/* ---------------- 用户 ---------------- */

const PERMS = [
  ['upload', '上传'],
  ['edit', '编辑'],
  ['rename', '重命名'],
  ['organize', '整理'],
  ['delete', '删除'],
  ['manage_links', '分享'],
  ['manage_users', '用户管理'],
  ['manage_settings', '设置'],
] as const

function UsersPanel({ users, onChange }: { users: CurrentUser[]; onChange: () => void }) {
  const { push } = useToast()
  const [open, setOpen] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [role, setRole] = useState('user')
  const [permissions, setPermissions] = useState<string[]>(['upload'])
  const [busy, setBusy] = useState(false)

  async function create() {
    setBusy(true)
    try {
      await api.post('/users', {
        username,
        password,
        role,
        permissions: Object.fromEntries(PERMS.map(([key]) => [key, permissions.includes(key)])),
      })
      push('用户已创建', 'ok')
      setOpen(false)
      setUsername('')
      setPassword('')
      onChange()
    } catch (error) {
      push(error instanceof Error ? error.message : '创建失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between border-b border-line px-3 py-2.5">
        <h3 className="flex items-center gap-2 text-[14px] font-medium">
          <Users className="h-4 w-4 text-muted" /> 用户
        </h3>
        <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
          <UserPlus className="h-3.5 w-3.5" /> 新建用户
        </Button>
      </div>
      <div className="divide-y divide-line/60">
        {users.map((user) => (
          <div key={user.id} className="flex min-w-0 flex-wrap items-center gap-2 px-3 py-2">
            <span className="min-w-0 flex-1 truncate text-[13px] font-medium">{user.username}</span>
            <Badge tone={user.role === 'admin' ? 'accent' : 'neutral'} className="shrink-0">
              {user.role === 'admin' ? '管理员' : '普通'}
            </Badge>
            <div className="flex min-w-0 max-w-[46%] flex-wrap gap-1">
              {user.role === 'admin' ? (
                <Badge tone="ok" className="px-1.5 py-0 text-[11.5px]">全部权限</Badge>
              ) : user.effective_permissions.length ? (
                user.effective_permissions.map((perm) => (
                  <Badge key={perm} className="px-1.5 py-0 text-[11.5px]">{perm}</Badge>
                ))
              ) : (
                <span className="text-[12px] text-muted">只读</span>
              )}
            </div>
            <span className="shrink-0 text-[12px] text-muted">{user.last_login_at ? formatTime(user.last_login_at) : '从未'}</span>
            <Badge tone={user.is_active ? 'ok' : 'err'} className="shrink-0 px-1.5 py-0 text-[11.5px]">
              {user.is_active ? '正常' : '禁用'}
            </Badge>
          </div>
        ))}
      </div>

      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="新建用户"
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>取消</Button>
            <Button variant="primary" loading={busy} onClick={() => void create()}>创建</Button>
          </>
        }
      >
        <div className="space-y-3">
          <Field label="用户名">
            <Input value={username} onChange={(event) => setUsername(event.target.value)} placeholder="至少 3 位" />
          </Field>
          <Field label="初始密码">
            <Input type="password" value={password} onChange={(event) => setPassword(event.target.value)} placeholder="至少 8 位" />
          </Field>
          <div>
            <span className="label">角色</span>
            <Segmented
              size="sm"
              value={role}
              onChange={setRole}
              options={[
                { value: 'user', label: '普通用户' },
                { value: 'admin', label: '管理员' },
              ]}
              full
              label="角色"
            />
          </div>
          {role === 'user' && (
            <div>
              <span className="label">权限</span>
              <div className="flex flex-wrap gap-1.5">
                {PERMS.map(([key, label]) => {
                  const active = permissions.includes(key)
                  return (
                    <button
                      key={key}
                      type="button"
                      onClick={() =>
                        setPermissions((prev) => (prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key]))
                      }
                      className={cn(
                        'rounded-md border px-2 py-1 text-[12px] transition',
                        active ? 'border-accent/40 bg-accent/10 text-accent' : 'border-line bg-elevated text-muted hover:text-ink',
                      )}
                    >
                      {label}
                    </button>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      </Dialog>
    </div>
  )
}

/* ---------------- 运行状态 ---------------- */

function SystemPanel({
  storage,
  settings,
  sources,
  onSaved,
  onRefresh,
}: {
  storage: StorageStatus
  settings: SettingsGroups
  sources: Source[]
  onSaved: (next: Partial<SettingsGroups>) => void
  onRefresh: () => void
}) {
  const { push } = useToast()
  const [autoCleanup, setAutoCleanup] = useState(Boolean((settings.dedup as { auto_cleanup?: boolean }).auto_cleanup))
  const [retention, setRetention] = useState(String((settings.trash as { retention_days?: number }).retention_days ?? 30))
  const [busy, setBusy] = useState(false)
  const [reconciling, setReconciling] = useState(false)

  async function save() {
    setBusy(true)
    try {
      await api.put('/settings', {
        values: {
          dedup: { auto_cleanup: autoCleanup },
          trash: { retention_days: Number(retention) || 30 },
        },
      })
      onSaved({ dedup: { auto_cleanup: autoCleanup }, trash: { retention_days: Number(retention) || 30 } })
      push('已保存', 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : '保存失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  async function reconcile() {
    setReconciling(true)
    try {
      await api.post('/scan', { target: 'library' })
      push('已加入完整性对账队列', 'ok')
    } catch (error) {
      push(error instanceof Error ? error.message : '对账失败', 'err')
    } finally {
      setReconciling(false)
    }
  }

  return (
    <div className="space-y-2.5">
      <div className="card overflow-hidden">
        <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
          <span className="text-[13px] font-medium">监控目录（{sources.length}）</span>
          <div className="flex items-center gap-1.5">
            <Button size="xs" variant="ghost" loading={reconciling} onClick={() => void reconcile()}>
              <Wand2 className="h-3 w-3" /> 完整性对账
            </Button>
            <Button size="xs" variant="ghost" onClick={onRefresh}>
              <RefreshCw className="h-3 w-3" />
            </Button>
          </div>
        </div>

        {sources.length === 0 ? (
          <p className="px-3 py-6 text-center text-[12px] text-muted">还没有来源目录。</p>
        ) : (
          <div className="divide-y divide-line/50">
            {sources.map((source) => (
              <div key={source.id} className="px-3 py-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span
                    className={cn(
                      'h-1.5 w-1.5 shrink-0 rounded-full',
                      source.watch_enabled ? 'bg-ok' : source.auto_scan ? 'bg-warn' : 'bg-muted/40',
                    )}
                  />
                  <span className="min-w-0 flex-1 truncate text-[13px] font-medium">{source.name}</span>
                  <span className="min-w-0 max-w-[38%] truncate font-mono text-[11.5px] text-muted">{source.path}</span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 pl-3.5 text-[11.5px] text-muted">
                  <span>
                    定时 <span className="text-ink/85">{source.auto_scan ? `${source.scan_interval_minutes || 30} 分` : '关闭'}</span>
                  </span>
                  <span>
                    监控{' '}
                    <span className={source.watch_enabled ? 'text-ok' : 'text-muted/70'}>
                      {source.watch_enabled ? `开 · 写稳 ${source.stability_seconds}s` : '关闭'}
                    </span>
                  </span>
                  <span>
                    最近扫描 <span className="text-ink/85">{source.last_scan_at ? relativeTime(source.last_scan_at) : '从未'}</span>
                  </span>
                  <span>
                    最近监控 <span className="text-ink/85">{source.last_watch_at ? relativeTime(source.last_watch_at) : '—'}</span>
                  </span>
                  {source.pending_candidates > 0 && (
                    <span className="text-warn">{source.pending_candidates} 个文件在等写稳</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid gap-2.5 lg:grid-cols-2">
        <div className="card p-3">
          <h3 className="flex items-center gap-2 text-[13px] font-medium">
            <Database className="h-3.5 w-3.5 text-muted" /> 数据与保留
          </h3>
          <div className="mt-2 space-y-1 text-[12px]">
            <Row label="数据库版本" value={storage.schema_revision ?? '未迁移'} mono />
            <Row label="磁盘" value={`${formatSize(storage.disk.free)} 可用 / ${formatSize(storage.disk.total)}`} />
          </div>
          <div className="mt-2.5 space-y-2.5">
            <Field label="回收站保留天数">
              <Input type="number" min={1} value={retention} onChange={(event) => setRetention(event.target.value)} />
            </Field>
            <span className="flex items-center gap-2 text-[12px] text-muted">
              自动清理重复文件
              <Toggle checked={autoCleanup} onChange={setAutoCleanup} label="自动清理重复文件" />
            </span>
            <div className="flex flex-wrap gap-2">
              <Button size="xs" variant="primary" loading={busy} onClick={() => void save()}>
                <Save className="h-3 w-3" /> 保存
              </Button>
              <a
                href="/api/system/backup"
                className="inline-flex h-7 items-center gap-1 rounded-lg border border-line bg-elevated px-2 text-[12px] text-ink transition hover:border-accent/50 hover:text-accent"
              >
                <Download className="h-3 w-3" /> 下载备份
              </a>
            </div>
          </div>
        </div>

        <div className="card p-3">
          <h3 className="flex items-center gap-2 text-[13px] font-medium">
            <Sparkles className="h-3.5 w-3.5 text-muted" /> 说明
          </h3>
          <ul className="mt-2 space-y-1.5 text-[12px] leading-relaxed text-muted">
            <li>定时扫描按目录各自的时间间隔排队，不会互相阻塞。</li>
            <li>实时监控每 15 秒看一次目录；文件大小与修改时间连续 N 秒不变才视为新文件。</li>
            <li>完整性对账会把「移动完成但没落库」的残留收敛成完成或补偿，并标记丢失的文件。</li>
          </ul>
        </div>
      </div>
    </div>
  )
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <span className="shrink-0 text-muted">{label}</span>
      <span className={cn('min-w-0 break-all text-right', mono && 'font-mono text-[12px]')}>{value}</span>
    </div>
  )
}


/* ---------------- 界面 ---------------- */

function UiPanel() {
  const { prefs, update, reset } = useUiPrefs()
  return (
    <div className="space-y-2.5">
      <div className="card space-y-3 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="text-[14px] font-medium">页面宽度</p>
            <p className="mt-0.5 text-[12px] text-muted">宽屏下铺满整页，或收窄成居中的阅读宽度。</p>
          </div>
          <Segmented
            value={prefs.width}
            onChange={(next) => update({ width: next as 'full' | 'centered' })}
            options={[
              { value: 'full', label: '全宽' },
              { value: 'centered', label: '居中' },
            ]}
          />
        </div>

        <div className="h-px bg-line/70" />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="text-[14px] font-medium">资源库浏览方式</p>
            <p className="mt-0.5 text-[12px] text-muted">
              懒加载：滚到底部自动加载下一批；分页：每页固定条数，手动翻页。
            </p>
          </div>
          <Segmented
            value={prefs.browse}
            onChange={(next) => update({ browse: next as 'lazy' | 'paged' })}
            options={[
              { value: 'lazy', label: '懒加载' },
              { value: 'paged', label: '分页' },
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="text-[14px] font-medium">每批数量</p>
            <p className="mt-0.5 text-[12px] text-muted">
              懒加载时是每次加载的条数，分页时是每页条数。当前 {prefs.pageSize} 条。
            </p>
          </div>
          <Segmented
            value={String(prefs.pageSize)}
            onChange={(next) => update({ pageSize: Number(next) })}
            options={[
              { value: '24', label: '24' },
              { value: '48', label: '48' },
              { value: '60', label: '60' },
              { value: '120', label: '120' },
              { value: '200', label: '200' },
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="text-[14px] font-medium">卡片密度</p>
            <p className="mt-0.5 text-[12px] text-muted">舒适：每行 3–5 张，信息更全；紧凑：每行 4–6 张。</p>
          </div>
          <Segmented
            value={prefs.cardDensity}
            onChange={(next) => update({ cardDensity: next as 'comfortable' | 'compact' })}
            options={[
              { value: 'comfortable', label: '舒适' },
              { value: 'compact', label: '紧凑' },
            ]}
          />
        </div>

        <div className="flex justify-end pt-1">
          <Button size="sm" variant="ghost" onClick={reset}>
            <RotateCcw className="h-3.5 w-3.5" /> 恢复默认
          </Button>
        </div>
      </div>
      <p className="px-1 text-[12px] text-muted/80">这些偏好只保存在当前浏览器，不影响其他设备。</p>
    </div>
  )
}
