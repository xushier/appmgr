import { useCallback, useEffect, useState } from 'react'
import { RotateCcw, Trash2 } from 'lucide-react'
import { api } from '@/lib/api'
import { CATEGORY_LABELS, type TrashItem } from '@/lib/types'
import { formatSize, relativeTime } from '@/lib/utils'
import { Badge, Button, Dialog, EmptyState, Spinner, useToast } from '@/components/ui'
import { PageHeader } from '@/components/PageHeader'

export function Trash() {
  const { push } = useToast()
  const [items, setItems] = useState<TrashItem[]>([])
  const [retention, setRetention] = useState(30)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<number | null>(null)
  const [purging, setPurging] = useState<TrashItem | null>(null)

  const load = useCallback(async () => {
    try {
      const data = await api.get<{ items: TrashItem[]; retention_days: number }>('/trash')
      setItems(data.items)
      setRetention(data.retention_days)
    } catch (error) {
      push(error instanceof Error ? error.message : '加载失败', 'err')
    } finally {
      setLoading(false)
    }
  }, [push])

  useEffect(() => {
    void load()
  }, [load])

  async function restore(item: TrashItem) {
    setBusy(item.id)
    try {
      const result = await api.post<{ path: string }>(`/trash/${item.id}/restore`)
      push(`已恢复到 ${result.path}`, 'ok')
      void load()
    } catch (error) {
      push(error instanceof Error ? error.message : '恢复失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  async function purge() {
    if (!purging) return
    setBusy(purging.id)
    try {
      await api.del(`/trash/${purging.id}`)
      push('已彻底删除', 'ok')
      setPurging(null)
      void load()
    } catch (error) {
      push(error instanceof Error ? error.message : '删除失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        eyebrow="Trash · 回收站"
        title="回收站"
        description="删除的文件先进这里；到期自动清理，恢复失败会落回待整理目录。"
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted">
          {items.length} 项 · 保留 {retention} 天，到期自动清理；恢复失败会落到待整理目录
        </p>
        <Button size="sm" variant="ghost" onClick={() => void load()}>刷新</Button>
      </div>

      {loading ? (
        <div className="card grid place-items-center py-24"><Spinner className="h-5 w-5" /></div>
      ) : items.length === 0 ? (
        <div className="card">
          <EmptyState
            icon={<Trash2 className="h-5 w-5" />}
            title="回收站是空的"
            hint="删除文件时它会先移到这里，同卷使用硬链接，几乎不占额外空间。"
          />
        </div>
      ) : (
        <div className="card overflow-hidden">
          <table className="w-full">
            <thead className="border-b border-line bg-elevated/40">
              <tr>
                <th className="th">文件</th>
                <th className="th w-28">应用</th>
                <th className="th w-24">类别</th>
                <th className="th w-20 text-right">体积</th>
                <th className="th w-24">剩余</th>
                <th className="th w-40 text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} className="border-b border-line/60 last:border-0 hover:bg-elevated/40">
                  <td className="td max-w-[340px]">
                    <p className="truncate text-[13px] font-medium">{item.display_name}</p>
                    <p className="truncate font-mono text-[12px] text-muted">{item.file?.path ?? '-'}</p>
                  </td>
                  <td className="td text-[13px] text-muted">{item.app_name ?? '-'}</td>
                  <td className="td"><Badge>{CATEGORY_LABELS[item.category] ?? item.category}</Badge></td>
                  <td className="td num text-right text-[13px] text-muted">{formatSize(item.file?.size)}</td>
                  <td className="td text-[12px] text-muted">
                    {item.retention_days_left === null ? '-' : `${item.retention_days_left} 天`}
                    <div className="text-[11.5px] text-muted/60">{relativeTime(item.updated_at)}</div>
                  </td>
                  <td className="td">
                    <div className="flex justify-end gap-1">
                      <Button size="sm" variant="secondary" loading={busy === item.id} onClick={() => void restore(item)}>
                        <RotateCcw className="h-3 w-3" /> 恢复
                      </Button>
                      <Button size="sm" variant="danger" onClick={() => setPurging(item)}>
                        <Trash2 className="h-3 w-3" /> 彻底删除
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Dialog
        open={Boolean(purging)}
        onClose={() => setPurging(null)}
        title="彻底删除？"
        description="会删除文件本身与记录，无法恢复。"
        footer={
          <>
            <Button variant="ghost" onClick={() => setPurging(null)}>取消</Button>
            <Button variant="danger" loading={busy === purging?.id} onClick={() => void purge()}>确认删除</Button>
          </>
        }
      >
        <p className="text-[13px] text-muted">{purging?.display_name}</p>
      </Dialog>
    </div>
  )
}