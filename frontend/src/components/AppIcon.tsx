import { useState } from 'react'
import { cn, initials } from '@/lib/utils'

// 与 F 盘一致：圆角方框 + 细边框 + 页面底色 + 内边距，图标本体 object-contain
const SIZES = {
  xs: 'h-7 w-7 rounded-md p-1 text-[11.5px]',
  sm: 'h-9 w-9 rounded-lg p-1 text-[13px]',
  md: 'h-11 w-11 rounded-[10px] p-[5px] text-sm',
  lg: 'h-16 w-16 rounded-xl p-1.5 text-lg sm:h-20 sm:w-20 sm:p-2',
  xl: 'h-20 w-20 rounded-2xl p-2 text-2xl sm:h-24 sm:w-24 sm:p-2.5 sm:text-3xl',
} as const

export function AppIcon({
  app,
  size = 'sm',
  className,
}: {
  app: { id: number; name: string; icon_path: string | null }
  size?: keyof typeof SIZES
  className?: string
}) {
  const [broken, setBroken] = useState(false)
  const show = Boolean(app.icon_path) && !broken

  return (
    <div
      className={cn(
        'grid shrink-0 place-items-center overflow-hidden border border-line/70 bg-bg font-semibold text-muted',
        SIZES[size],
        className,
      )}
      title={app.name}
    >
      {show ? (
        <img
          src={`/api/apps/${app.id}/icon`}
          alt=""
          className="h-full w-full object-contain"
          onError={() => setBroken(true)}
          loading="lazy"
        />
      ) : (
        <span className="select-none tracking-tight">{initials(app.name)}</span>
      )}
    </div>
  )
}