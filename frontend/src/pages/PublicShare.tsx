import { useCallback, useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { Download, KeyRound, Loader2, ShieldCheck } from 'lucide-react'
import { api, ApiError } from '@/lib/api'
import { formatSize, formatTime } from '@/lib/utils'
import { Button, Field, Input, useToast } from '@/components/ui'

interface PublicInfo {
  token: string
  name: string | null
  requires_password: boolean
  expires_at: string | null
  max_downloads: number | null
  download_count: number
  remaining: number | null
  size: number | null
}

export function PublicShare() {
  const { token = '' } = useParams<{ token: string }>()
  const { push } = useToast()
  const [info, setInfo] = useState<PublicInfo | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [password, setPassword] = useState('')
  const [unlocked, setUnlocked] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const data = await api.get<PublicInfo>(`/public/shares/${token}`)
      setInfo(data)
      if (!data.requires_password) {
        await api.post(`/public/shares/${token}/unlock`, {})
        setUnlocked(true)
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '分享不可用')
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    void load()
  }, [load])

  async function unlock(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    try {
      await api.post(`/public/shares/${token}/unlock`, { password })
      setUnlocked(true)
      push('已解锁', 'ok')
    } catch (err) {
      push(err instanceof Error ? err.message : '解锁失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid min-h-screen place-items-center bg-bg px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-4 flex items-center gap-2">
          <div className="grid h-8 w-8 place-items-center rounded-lg bg-accent text-xs font-bold text-accent-ink">A</div>
          <span className="text-xs text-muted">App Manager 分享</span>
        </div>

        <div className="card p-6">
          {loading ? (
            <div className="grid place-items-center py-10"><Loader2 className="h-5 w-5 animate-spin text-muted" /></div>
          ) : error ? (
            <div className="py-6 text-center">
              <p className="text-sm font-medium">无法访问</p>
              <p className="mt-1 text-xs text-muted">{error}</p>
            </div>
          ) : info ? (
            <>
              <div className="flex items-start gap-3">
                <div className="grid h-11 w-11 shrink-0 place-items-center rounded-xl border border-line bg-elevated text-accent">
                  <ShieldCheck className="h-5 w-5" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold">{info.name ?? '未命名文件'}</p>
                  <p className="mt-0.5 text-[12px] text-muted">
                    {formatSize(info.size)} · 剩余下载{' '}
                    {info.remaining === null ? '不限' : `${info.remaining} 次`}
                    {info.expires_at ? ` · ${formatTime(info.expires_at)} 到期` : ''}
                  </p>
                </div>
              </div>

              <div className="mt-5">
                {info.requires_password && !unlocked ? (
                  <form onSubmit={unlock} className="space-y-3">
                    <Field label="访问口令">
                      <Input
                        type="password"
                        value={password}
                        onChange={(event) => setPassword(event.target.value)}
                        placeholder="请输入分享口令"
                        autoFocus
                      />
                    </Field>
                    <Button type="submit" variant="primary" className="w-full" loading={busy}>
                      <KeyRound className="h-3.5 w-3.5" /> 解锁
                    </Button>
                  </form>
                ) : (
                  <a
                    href={`/api/public/shares/${token}/download`}
                    className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-accent text-sm font-medium text-accent-ink transition hover:brightness-110"
                  >
                    <Download className="h-4 w-4" /> 下载文件
                  </a>
                )}
              </div>

              <p className="mt-4 text-[12px] leading-relaxed text-muted/80">
                下载票据保存在 HttpOnly Cookie 中，有效 10 分钟；开始下载后自动延长，保证大文件不中断。
              </p>
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}