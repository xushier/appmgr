import { cn } from '@/lib/utils'

/**
 * 应用标志：四个圆角方块（2×2 的 app 宫格）。
 * 与 public/favicon.svg 同一造型：外面是圆角底色块，里面四个方块。
 * 用 currentColor 画方块，外面的底色由 bg-accent + text-accent-ink 控制。
 */
export function Logo({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        'grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-accent text-accent-ink shadow-sm',
        className,
      )}
      aria-hidden
    >
      <svg viewBox="0 0 32 32" className="h-[66%] w-[66%]">
        <rect x="3" y="3" width="11" height="11" rx="2.8" fill="currentColor" />
        <rect x="18" y="3" width="11" height="11" rx="2.8" fill="currentColor" fillOpacity="0.62" />
        <rect x="3" y="18" width="11" height="11" rx="2.8" fill="currentColor" fillOpacity="0.62" />
        <rect x="18" y="18" width="11" height="11" rx="2.8" fill="currentColor" />
      </svg>
    </span>
  )
}
