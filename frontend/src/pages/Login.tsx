import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, Boxes, Loader2, ShieldCheck } from 'lucide-react'
import { useAuth } from '@/lib/auth'
import { Button, Field, Input, useToast } from '@/components/ui'

export function Login() {
  const { setup, login, setupAdmin, loading } = useAuth()
  const navigate = useNavigate()
  const { push } = useToast()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)

  const initializing = setup ? !setup.initialized : false

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (initializing && password !== confirm) {
      push('两次输入的密码不一致', 'err')
      return
    }
    setBusy(true)
    try {
      if (initializing) {
        await setupAdmin(username.trim(), password)
        push('初始化完成，开始使用吧', 'ok')
      } else {
        await login(username.trim(), password)
      }
      navigate('/', { replace: true })
    } catch (error) {
      push(error instanceof Error ? error.message : '操作失败', 'err')
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <div className="grid min-h-screen place-items-center bg-bg">
        <Loader2 className="h-5 w-5 animate-spin text-muted" />
      </div>
    )
  }

  return (
    <div className="grid min-h-screen bg-bg lg:grid-cols-[1.05fr_1fr]">
      <div className="relative hidden overflow-hidden border-r border-line bg-panel lg:block">
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_20%_20%,hsl(var(--accent)/.18),transparent_55%),radial-gradient(circle_at_75%_75%,hsl(var(--accent)/.10),transparent_50%)]" />
        <div className="relative flex h-full flex-col justify-between p-12">
          <div className="flex items-center gap-3">
            <div className="grid h-10 w-10 place-items-center rounded-xl bg-accent text-sm font-bold text-accent-ink">
              A
            </div>
            <div>
              <p className="text-sm font-semibold tracking-tight">App Manager</p>
              <p className="text-xs text-muted">NAS 软件库管理</p>
            </div>
          </div>

          <div className="max-w-md">
            <h1 className="text-[26px] font-semibold leading-snug tracking-tight">
              把散落的安装包，
              <br />
              变成一个能检索的软件库。
            </h1>
            <p className="mt-4 text-sm leading-relaxed text-muted">
              扫描同步目录，解析版本与图标，按模板整理进 Z 目录。
              全流程可审计、可回滚、可分享。
            </p>
            <div className="mt-8 grid grid-cols-2 gap-3">
              {[
                { icon: Boxes, title: '自动入库', text: '解析 exe / msi / 压缩包' },
                { icon: ShieldCheck, title: '两阶段整理', text: '中断也能收敛回一致' },
              ].map((item) => {
                const Icon = item.icon
                return (
                  <div key={item.title} className="rounded-xl border border-line bg-bg/60 p-3">
                    <Icon className="h-4 w-4 text-accent" strokeWidth={1.8} />
                    <p className="mt-2 text-xs font-medium">{item.title}</p>
                    <p className="mt-0.5 text-[12px] text-muted">{item.text}</p>
                  </div>
                )
              })}
            </div>
          </div>

          <p className="text-[12px] text-muted/70">
            v0.2 · 单镜像部署 · {setup?.mount_root ?? '/data/mount'}
          </p>
        </div>
      </div>

      <div className="flex items-center justify-center px-5 py-12">
        <div className="w-full max-w-sm">
          <div className="mb-7 lg:hidden">
            <div className="mb-3 grid h-10 w-10 place-items-center rounded-xl bg-accent text-sm font-bold text-accent-ink">
              A
            </div>
            <p className="text-sm font-semibold">App Manager</p>
          </div>

          <h2 className="text-xl font-semibold tracking-tight">{initializing ? '初始化管理员' : '登录'}</h2>
          <p className="mt-1.5 text-xs leading-relaxed text-muted">
            {initializing
              ? '当前数据库还没有用户，创建第一个管理员账号即可开始。'
              : '使用你的账号登录，会话保存在 HttpOnly Cookie 中。'}
          </p>

          <form onSubmit={submit} className="mt-6 space-y-3.5">
            <Field label="用户名">
              <Input
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                autoComplete="username"
                placeholder={initializing ? 'admin' : '你的用户名'}
                autoFocus
                required
                minLength={3}
              />
            </Field>
            <Field label="密码" hint={initializing ? '至少 8 位，首次登录后可在设置里修改' : undefined}>
              <Input
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                autoComplete={initializing ? 'new-password' : 'current-password'}
                required
                minLength={initializing ? 8 : 1}
              />
            </Field>
            {initializing && (
              <Field label="确认密码">
                <Input
                  type="password"
                  value={confirm}
                  onChange={(event) => setConfirm(event.target.value)}
                  autoComplete="new-password"
                  required
                />
              </Field>
            )}

            <Button type="submit" variant="primary" className="w-full" loading={busy}>
              {initializing ? '创建并进入' : '登录'}
              {!busy && <ArrowRight className="h-4 w-4" />}
            </Button>
          </form>

          {initializing && setup && (
            <div className="mt-5 rounded-lg border border-line bg-panel px-3 py-2.5 text-[12px] leading-relaxed text-muted">
              挂载目录 <span className="font-mono text-ink">{setup.mount_root}</span>
              {!setup.mount_writable && <span className="text-warn">（当前不可写）</span>}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}