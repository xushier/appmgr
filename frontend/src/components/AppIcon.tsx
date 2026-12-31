import { useState } from 'react'
import { cn, initials } from '@/lib/utils'

// 容器：圆角 + 裁切（overflow-hidden）+ 细边与投影；图标铺满容器，所以方图标的四角
// 会被容器切成圆角，与容器保持平行。有图标时不加内边距，没有图标时才留给首字母。
const SIZES = {
  xs: 'h-7 w-7 rounded-[7px] text-[11.5px]',
  sm: 'h-9 w-9 rounded-[9px] text-[13px]',
  md: 'h-11 w-11 rounded-[11px] text-sm',
  lg: 'h-16 w-16 rounded-[16px] text-lg sm:h-20 sm:w-20 sm:rounded-[20px]',
  xl: 'h-20 w-20 rounded-[20px] text-2xl sm:h-24 sm:w-24 sm:rounded-[22px] sm:text-3xl',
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
        'grid shrink-0 place-items-center overflow-hidden bg-panel font-semibold text-muted',
        'ring-1 ring-line/60 shadow-[0_1px_2px_hsl(var(--shadow)/0.10),0_4px_10px_-4px_hsl(var(--shadow)/0.28)]',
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
