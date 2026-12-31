import { useCallback, useEffect, useState } from 'react'
import { Copy, Link2, ShieldOff, SquareArrowOutUpRight } from 'lucide-react'
import { api } from '@/lib/api'
import type { ShareLink } from '@/lib/types'
import { cn, copyText, formatTime } from '@/lib/utils'
import { Badge, Button, EmptyState, Spinner, useToast } from '@/components/ui'
import { PageHeader } from '@/components/PageHeader'

export function Shares() {
  const { push } = useToast()
  const [items, setItems] = useState<ShareLink[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<number | null>(null)

  const load = useCallback(async () => {
    try {
      const data = await api.get<{ items: ShareLink[] }>('/shares')
      setItems(data.items)
    } catch (error) {
      push(error instanceof Error ? error.message : '加载失败', 'err')
    } finally {
      setLoading(false)
    }
  }, [push])

  useEffect(() => {
    void load()
  }, [load])

  async function revoke(share: ShareLink) {
    setBusy(share.id)
    try {
      await api.del(`/shares/${share.id}`)
      push('已撤销', 'ok')
      void load()
    } catch (error) {
      push(error instanceof Error ? error.message : '撤销失败', 'err')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        eyebrow="Shares · 分享链接"
        title="我的分享"
        description="对外分享的下载链接，可设口令、有效期与下载次数上限。"
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted">
          {items.length} 个链接 · 下载按 ticket 计数，同一 ticket 的多次 Range 请求只算一次
        </p>
        <Button size="sm" variant="ghost" onClick={() => void load()}>刷新</Button>
      </div>

      {loading ? (
        <div className="card grid place-items-center py-24"><Spinner className="h-5 w-5" /></div>
      ) : items.length === 0 ? (
        <div className="card">
          <EmptyState
            icon={<Link2 className="h-5 w-5" />}
            title="还没有分享链接"
            hint="在应用详情的文件行点「创建分享」，可以设置口令、有效期与下载次数上限。"
          />
        </div>
      ) : (
        <div className="space-y-2">
          {items.map((share) => {
            const url = `${window.location.origin}/share/${share.token}`
            const revoked = Boolean(share.revoked_at)
            const limited = share.max_downloads !== null && share.download_count >= share.max_downloads
            return (
              <div key={share.id} className={cn('card px-4 py-3', revoked && 'opacity-60')}>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-[13px]">{share.token.slice(0, 14)}…</span>
                  {share.has_password && <Badge tone="accent">口令</Badge>}
                  {revoked && <Badge tone="err">已撤销</Badge>}
                  {limited && !revoked && <Badge tone="warn">已达次数上限</Badge>}
                  {share.expires_at && !revoked && <Badge>到期 {formatTime(share.expires_at)}</Badge>}
                  <span className="flex-1" />
                  <span className="text-[12px] text-muted">
                    下载 <span className="num text-ink">{share.download_count}</span>
                    {share.max_downloads !== null ? ` / ${share.max_downloads}` : ''}
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <code className="min-w-0 flex-1 truncate rounded-md border border-line bg-elevated px-2 py-1 font-mono text-[12px] text-muted">
                    {url}
                  </code>
                  <Button size="sm" variant="secondary" onClick={() => { void copyText(url); push('链接已复制', 'ok') }}>
                    <Copy className="h-3 w-3" /> 复制
                  </Button>
                  <a
                    href={`/share/${share.token}`}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-8 items-center gap-1 rounded-lg border border-line bg-elevated px-2.5 text-xs text-ink transition hover:border-accent/50 hover:text-accent"
                  >
                    <SquareArrowOutUpRight className="h-3 w-3" /> 打开
                  </a>
                  {!revoked && (
                    <Button size="sm" variant="danger" loading={busy === share.id} onClick={() => void revoke(share)}>
                      <ShieldOff className="h-3 w-3" /> 撤销
                    </Button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}