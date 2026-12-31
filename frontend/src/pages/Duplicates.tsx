import { useCallback, useEffect, useState } from 'react'
import { Files, RefreshCw, ScanSearch, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { displayPath, formatSize, shortDisplayPath } from '@/lib/utils'
import { Button, Dialog, EmptyState, Spinner, useToast } from '@/components/ui'
import { PageHeader } from '@/components/PageHeader'

interface FileBrief {
  id: number
  path: string
  size: number
  sha256: string | null
  dedup_state: string
}

interface DuplicateGroup {
  keep: FileBrief
  duplicates: FileBrief[]
  size: number
  wasted: number
}

interface DuplicateResponse {
  items: DuplicateGroup[]
  total: number
  wasted: number
}

export function Duplicates() {
  const { push } = useToast()
  const [data, setData] = useState<DuplicateResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [scanning, setScanning] = useState(false)
  const [confirm, setConfirm] = useState<DuplicateGroup | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      setData(await api.get<DuplicateResponse>('/files/duplicates'))
    } catch (error) {
      push(error instanceof Error ? error.message : '加载失败', 'err')
    } finally {
      setLoading(false)
    }
  }, [push])

  useEffect(() => {
    void load()
  }, [load])

  async function startScan() {
    setScanning(true)
    try {
      await api.post('/files/dedup/scan')
      push('已加入检测队列，完成后自动刷新', 'ok')
      window.setTimeout(() => void load(), 4000)
    } catch (error) {
      push(error instanceof Error ? error.message : '检测失败', 'err')
    } finally {
      setScanning(false)
    }
  }

  async function merge(group: DuplicateGroup) {
    setBusy(true)
    let failed = 0
    for (const item of group.duplicates) {
      try {
        await api.post(`/files/${item.id}/dedup?action=quarantine`)
      } catch {
        failed += 1
      }
    }
    setBusy(false)
    setConfirm(null)
    push(failed ? `已合并，${failed} 个失败` : `已合并 ${group.duplicates.length} 个重复文件`, failed ? 'err' : 'ok')
    void load()
  }

  return (
    <div className="space-y-3">
      <PageHeader
        eyebrow="Duplicates · 重复文件"
        title="重复文件"
        description="按内容指纹（SHA-256）找出的重复文件，可一键合并到隔离区。"
      />
      <div className="card flex flex-wrap items-center gap-2 p-2.5">
        <div className="min-w-0 flex-1">
          <p className="text-[13px] font-medium">重复文件</p>
          <p className="mt-0.5 text-[12px] leading-relaxed text-muted">
            内容指纹（SHA-256）相同的文件。大文件默认不算指纹，检测时会先补算再比对。
          </p>
        </div>
        <div className="flex items-center gap-2">
          {data && (
            <span className="text-[12px] text-muted">
              {data.total} 组 · 可释放 <span className="num text-ink">{formatSize(data.wasted)}</span>
            </span>
          )}
          <Button size="sm" variant="primary" onClick={() => void startScan()} loading={scanning}>
            <ScanSearch className="h-3.5 w-3.5" /> 立即检测
          </Button>
          <Button size="sm" variant="ghost" onClick={() => void load()} loading={loading}>
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {loading ? (
        <div className="card grid place-items-center py-20">
          <Spinner />
        </div>
      ) : !data || data.items.length === 0 ? (
        <div className="card">
          <EmptyState
            icon={<Files className="h-5 w-5" />}
            title="没有发现重复文件"
            hint="来源目录、监控下载和上传进来的文件都会按指纹比对；新增文件后可点「立即检测」。"
          />
        </div>
      ) : (
        <div className="space-y-2">
          {data.items.map((group) => (
            <div key={group.keep.id} className="card p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-ok/10 px-1.5 text-[11.5px] leading-[18px] text-ok">保留</span>
                <span className="min-w-0 flex-1 truncate text-[13px] font-medium" title={displayPath(group.keep.path)}>
                  {shortDisplayPath(group.keep.path, 3)}
                </span>
                <span className="num shrink-0 text-[12px] text-muted">{formatSize(group.size)}</span>
                <Button size="sm" variant="secondary" onClick={() => setConfirm(group)}>
                  <Trash2 className="h-3 w-3" /> 合并 {group.duplicates.length} 个
                </Button>
              </div>
              <div className="mt-1.5 space-y-1 border-t border-line/60 pt-1.5">
                {group.duplicates.map((dup) => (
                  <div key={dup.id} className="flex min-w-0 items-center gap-2 text-[12px] text-muted">
                    <span className="rounded bg-elevated px-1.5 text-[11.5px] leading-[16px]">重复</span>
                    <span className="min-w-0 flex-1 truncate" title={displayPath(dup.path)}>
                      {displayPath(dup.path)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}

      <Dialog
        open={Boolean(confirm)}
        onClose={() => setConfirm(null)}
        title="合并重复文件？"
        description="重复项会移入隔离区（回收站之外），保留的那份不动。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirm(null)}>
              取消
            </Button>
            <Button variant="primary" loading={busy} onClick={() => confirm && void merge(confirm)}>
              确认合并
            </Button>
          </>
        }
      >
        {confirm && (
          <div className="space-y-1.5 text-[12.5px]">
            <p className="text-muted">保留：</p>
            <p className="break-all font-mono text-[12px]">{displayPath(confirm.keep.path)}</p>
            <p className="mt-2 text-muted">移入隔离区：</p>
            {confirm.duplicates.map((dup) => (
              <p key={dup.id} className="break-all font-mono text-[12px]">
                {displayPath(dup.path)}
              </p>
            ))}
            <p className="mt-2 text-muted">
              可释放 <span className="num text-ink">{formatSize(confirm.wasted)}</span>
            </p>
          </div>
        )}
      </Dialog>
    </div>
  )
}