import { Outlet, useLocation, useNavigate, NavLink } from 'react-router-dom'
import {
  Activity,
  Boxes,
  Files,
  Link2,
  LogOut,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Settings as SettingsIcon,
  Sun,
  Trash2,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { useAuth } from '@/lib/auth'
import { useTheme } from '@/lib/theme'
import { useUiPrefs } from '@/lib/prefs'
import { cn, initials } from '@/lib/utils'
import { Segmented } from '@/components/ui'

const NAV = [
  { to: '/', label: '资源库', icon: Boxes, end: true },
  { to: '/jobs', label: '日志', icon: Activity },
  { to: '/duplicates', label: '重复文件', icon: Files },
  { to: '/trash', label: '回收站', icon: Trash2 },
  { to: '/shares', label: '我的分享', icon: Link2 },
  { to: '/settings', label: '设置', icon: SettingsIcon },
]

const STORAGE_KEY = 'appm-sidebar'

export function Layout() {
  const { prefs } = useUiPrefs()
  const { user, logout } = useAuth()
  const { theme, toggle } = useTheme()
  const location = useLocation()
  const navigate = useNavigate()

  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(STORAGE_KEY) === 'rail')

  useEffect(() => {
    localStorage.setItem(STORAGE_KEY, collapsed ? 'rail' : 'full')
  }, [collapsed])

  const current = NAV.find((item) =>
    item.end ? location.pathname === item.to : location.pathname.startsWith(item.to),
  )
  const title = current?.label ?? (location.pathname.startsWith('/apps') ? '应用详情' : 'App Manager')

  return (
    <div className="flex min-h-screen bg-bg">
      <aside
        className={cn(
          'sticky top-0 hidden h-screen shrink-0 flex-col border-r border-line bg-panel/70 py-4 transition-[width] duration-300 ease-[cubic-bezier(.22,1,.36,1)] md:flex',
          collapsed ? 'w-[68px] px-2' : 'w-[228px] px-3',
        )}
      >
        <div className={cn('flex items-center pb-5', collapsed ? 'justify-center px-0' : 'gap-2.5 px-2')}>
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-accent text-sm font-bold text-accent-ink shadow-sm">
            A
          </div>
          {!collapsed && (
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold tracking-tight">App Manager</p>
              <p className="truncate text-[12px] text-muted">NAS 软件库</p>
            </div>
          )}
        </div>

        <nav className="flex flex-1 flex-col gap-0.5">
          {NAV.map((item) => {
            const Icon = item.icon
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  cn(
                    'group flex items-center rounded-lg py-2 text-[14px] transition',
                    collapsed ? 'justify-center px-0' : 'gap-2.5 px-2.5',
                    isActive
                      ? 'bg-accent/10 font-medium text-accent'
                      : 'text-muted hover:bg-elevated hover:text-ink',
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" strokeWidth={1.8} />
                {!collapsed && <span className="min-w-0 flex-1 truncate">{item.label}</span>}
              </NavLink>
            )
          })}
        </nav>

        <div
          className={cn(
            'flex items-center rounded-lg border border-line bg-elevated',
            collapsed ? 'flex-col gap-1 px-1 py-2' : 'gap-2 px-2 py-1.5',
          )}
        >
          <div className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-accent/15 text-[12px] font-semibold text-accent">
            {initials(user?.username ?? '?')}
          </div>
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-medium">{user?.username}</p>
              <p className="truncate text-[11.5px] text-muted">{user?.role === 'admin' ? '管理员' : '普通用户'}</p>
            </div>
          )}
          <button
            onClick={toggle}
            className="rounded-md p-1.5 text-muted transition hover:bg-panel hover:text-ink"
            title={theme === 'dark' ? '切换到浅色' : '切换到深色'}
          >
            {theme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>
          <button
            onClick={() => void logout()}
            className="rounded-md p-1.5 text-muted transition hover:bg-panel hover:text-err"
            title="退出登录"
          >
            <LogOut className="h-3.5 w-3.5" />
          </button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-2 border-b border-line bg-bg/85 px-3 backdrop-blur-md sm:gap-3 sm:px-5">
          <button
            onClick={() => setCollapsed((prev) => !prev)}
            className="hidden rounded-lg p-1.5 text-muted transition hover:bg-elevated hover:text-ink md:inline-flex"
            title={collapsed ? '展开侧栏' : '收起侧栏'}
            aria-label={collapsed ? '展开侧栏' : '收起侧栏'}
          >
            {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
          </button>
          <h1 className="min-w-0 truncate text-sm font-semibold tracking-tight">{title}</h1>
          <div className="flex-1" />
          <button
            onClick={toggle}
            className="rounded-lg border border-line bg-panel p-2 text-muted transition hover:text-ink md:hidden"
            aria-label="切换主题"
          >
            {theme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>
        </header>

        <div className="border-b border-line px-3 py-2 md:hidden">
          <Segmented
            size="xs"
            scroll
            full
            value={current?.to ?? '/'}
            onChange={(next) => navigate(next)}
            options={NAV.map((item) => ({ value: item.to, label: item.label }))}
            className="w-full"
            label="主导航"
          />
        </div>

        <main
          className={cn(
            'w-full flex-1 px-3 py-3.5 sm:px-5 sm:py-5',
            prefs.width === 'centered' && 'mx-auto max-w-[1320px]',
          )}
        >
          <Outlet />
        </main>
      </div>
    </div>
  )
}