import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import { Loader2, X } from 'lucide-react'
import { cn } from '@/lib/utils'

/* ---------------- Button ---------------- */

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'subtle'
type Size = 'xs' | 'sm' | 'md'

const VARIANT: Record<Variant, string> = {
  primary:
    'bg-accent text-accent-ink border-transparent hover:brightness-110 active:brightness-95 shadow-sm font-medium',
  secondary: 'bg-elevated text-ink border-line hover:border-accent/50 hover:text-accent',
  ghost: 'bg-transparent text-muted border-transparent hover:text-ink hover:bg-elevated',
  danger: 'bg-transparent text-err border-line hover:border-err/40 hover:bg-err/10',
  subtle: 'bg-elevated text-ink border-transparent hover:bg-line/60',
}

const SIZE: Record<Size, string> = {
  xs: 'h-7 px-2 text-[12px] gap-1',
  sm: 'h-8 px-3 text-xs gap-1.5',
  md: 'h-9 px-4 text-sm gap-2',
}

export function Button({
  variant = 'secondary',
  size = 'md',
  loading,
  className,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant
  size?: Size
  loading?: boolean
}) {
  return (
    <button
      {...props}
      disabled={props.disabled || loading}
      className={cn(
        'inline-flex shrink-0 select-none items-center justify-center whitespace-nowrap rounded-lg border transition-all duration-150',
        'disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30',
        VARIANT[variant],
        SIZE[size],
        className,
      )}
    >
      {loading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
      {children}
    </button>
  )
}

/* ---------------- Inputs ---------------- */

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cn('field', className)} />
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block min-w-0">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[12px] leading-relaxed text-muted/80">{hint}</span>}
    </label>
  )
}

/* ---------------- Segmented（滑块，替代下拉与 tabs）---------------- */

export interface SegmentedOption<T extends string> {
  value: T
  label: ReactNode
  count?: number
  icon?: ReactNode
  title?: string
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  size = 'md',
  scroll = false,
  full = false,
  className,
  label,
}: {
  options: SegmentedOption<T>[]
  value: T
  onChange: (value: T) => void
  size?: 'xs' | 'sm' | 'md'
  scroll?: boolean
  full?: boolean
  className?: string
  label?: string
}) {
  const trackRef = useRef<HTMLDivElement>(null)
  const [thumb, setThumb] = useState({ x: 0, w: 0, ready: false })
  const [animate, setAnimate] = useState(false)

  const measure = useCallback(() => {
    const track = trackRef.current
    if (!track) return
    const active = track.querySelector<HTMLElement>('[data-active="true"]')
    if (!active) return
    const trackRect = track.getBoundingClientRect()
    const rect = active.getBoundingClientRect()
    setThumb({
      x: rect.left - trackRect.left + track.scrollLeft,
      w: rect.width,
      ready: rect.width > 0,
    })
  }, [])

  useLayoutEffect(() => {
    measure()
  }, [measure, value, options.length])

  // 首帧不播放滑块动画，之后才启用
  useEffect(() => {
    const id = window.requestAnimationFrame(() => setAnimate(true))
    return () => window.cancelAnimationFrame(id)
  }, [])

  useEffect(() => {
    const track = trackRef.current
    if (!track) return undefined
    const observer = new ResizeObserver(() => measure())
    observer.observe(track)
    return () => observer.disconnect()
  }, [measure])

  // 选项多时把当前项滚进可视区
  useEffect(() => {
    if (!scroll) return
    const track = trackRef.current
    const active = track?.querySelector<HTMLElement>('[data-active="true"]')
    active?.scrollIntoView({ inline: 'nearest', block: 'nearest', behavior: 'smooth' })
  }, [scroll, value])

  const pad = size === 'xs' ? 'px-2 py-1 text-[12px]' : size === 'sm' ? 'px-2.5 py-1 text-[12.5px]' : 'px-3 py-1.5 text-[13px]'
  const gap = size === 'xs' ? 'gap-0.5' : 'gap-1'

  return (
    <div
      className={cn(
        'relative min-w-0 rounded-lg border border-line bg-elevated p-[3px]',
        full ? 'block w-full' : 'inline-flex max-w-full align-middle',
        scroll && 'overflow-x-auto no-scrollbar',
        className,
      )}
    >
      <div ref={trackRef} className={cn('relative flex', gap, full && 'w-full')} role="tablist" aria-label={label}>
        {thumb.ready && (
          <span
            aria-hidden
            style={{ transform: `translateX(${thumb.x}px)`, width: thumb.w }}
            className={cn(
              'pointer-events-none absolute bottom-0 top-0 rounded-[6px] border border-line bg-panel shadow-sm',
              animate && 'transition-[transform,width] duration-300 ease-[cubic-bezier(.22,1,.36,1)]',
            )}
          />
        )}
        {options.map((option) => {
          const active = option.value === value
          return (
            <button
              key={option.value}
              type="button"
              role="tab"
              aria-selected={active}
              data-active={active || undefined}
              title={option.title ?? (typeof option.label === 'string' ? option.label : undefined)}
              onClick={() => onChange(option.value)}
              className={cn(
                'relative z-10 flex shrink-0 items-center justify-center gap-1 rounded-[6px] font-medium transition-colors duration-150',
                pad,
                full && 'flex-1',
                active ? 'text-ink' : 'text-muted/90 hover:text-ink',
              )}
            >
              {option.icon}
              <span className="whitespace-nowrap">{option.label}</span>
              {typeof option.count === 'number' && (
                <span
                  className={cn(
                    'num rounded px-1 text-[11.5px] leading-4 transition-colors',
                    active ? 'bg-accent/12 text-accent' : 'bg-line/50 text-muted',
                  )}
                >
                  {option.count}
                </span>
              )}
            </button>
          )
        })}
      </div>
    </div>
  )
}

/* ---------------- VerticalSegmented（纵向滑块，用于侧边索引） ---------------- */

export interface VerticalOption<T extends string> {
  value: T
  label: ReactNode
  count?: number
  title?: string
}

export function VerticalSegmented<T extends string>({
  options,
  value,
  onChange,
  className,
  label,
}: {
  options: VerticalOption<T>[]
  value: T
  onChange: (value: T) => void
  className?: string
  label?: string
}) {
  const trackRef = useRef<HTMLDivElement>(null)
  const [thumb, setThumb] = useState({ y: 0, h: 0, ready: false })
  const [animate, setAnimate] = useState(false)

  const measure = useCallback(() => {
    const track = trackRef.current
    if (!track) return
    const active = track.querySelector<HTMLElement>('[data-active="true"]')
    if (!active) return
    const trackRect = track.getBoundingClientRect()
    const rect = active.getBoundingClientRect()
    setThumb({ y: rect.top - trackRect.top + track.scrollTop, h: rect.height, ready: rect.height > 0 })
  }, [])

  useLayoutEffect(() => {
    measure()
  }, [measure, value, options.length])

  useEffect(() => {
    const id = window.requestAnimationFrame(() => setAnimate(true))
    return () => window.cancelAnimationFrame(id)
  }, [])

  useEffect(() => {
    const track = trackRef.current
    if (!track) return undefined
    const observer = new ResizeObserver(() => measure())
    observer.observe(track)
    return () => observer.disconnect()
  }, [measure])

  useEffect(() => {
    const track = trackRef.current
    const active = track?.querySelector<HTMLElement>('[data-active="true"]')
    active?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' })
  }, [value])

  return (
    <div ref={trackRef} role="tablist" aria-label={label} className={cn('relative flex flex-col gap-0.5', className)}>
      {thumb.ready && (
        <span
          aria-hidden
          style={{ transform: `translateY(${thumb.y}px)`, height: thumb.h }}
          className={cn(
            'pointer-events-none absolute inset-x-0 top-0 rounded-lg bg-panel shadow-sm ring-1 ring-line/80',
            animate && 'transition-[transform,height] duration-300 ease-[cubic-bezier(.22,1,.36,1)]',
          )}
        />
      )}
      {options.map((option) => {
        const active = option.value === value
        return (
          <button
            key={option.value}
            type="button"
            role="tab"
            aria-selected={active}
            data-active={active || undefined}
            title={option.title ?? (typeof option.label === 'string' ? option.label : undefined)}
            onClick={() => onChange(option.value)}
            className={cn(
              'relative z-10 flex shrink-0 items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-xs font-medium transition-colors duration-150',
              active ? 'text-ink' : 'text-muted hover:text-ink',
            )}
          >
            <span className="min-w-0 flex-1 truncate">{option.label}</span>
            {typeof option.count === 'number' && (
              <span className={cn('num shrink-0 text-[12px] tabular-nums', active ? 'text-accent' : 'text-muted/80')}>
                {option.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

/* ---------------- Toggle ---------------- */

/** 开关 + 数值输入（单位在框内、与输入部分以分隔线隔开）；关闭时输入框不可用。 */
export function SwitchField({
  checked,
  onCheckedChange,
  value,
  onValueChange,
  unit,
  min = 1,
  max = 100000,
  step = 1,
  label,
  onCommit,
}: {
  checked: boolean
  onCheckedChange: (next: boolean) => void
  value: string
  onValueChange: (next: string) => void
  unit: string
  min?: number
  max?: number
  step?: number
  label?: string
  /** 失焦或回车时提交，避免每输入一位就发一次请求 */
  onCommit?: () => void
}) {
  return (
    <div className="flex items-center gap-2">
      <Toggle checked={checked} onChange={onCheckedChange} label={label} />
      <div
        className={cn(
          'flex h-7 items-center overflow-hidden rounded-lg border bg-elevated transition',
          checked ? 'border-line' : 'border-line/60 opacity-45',
        )}
      >
        <input
          type="number"
          inputMode="numeric"
          min={min}
          max={max}
          step={step}
          value={value}
          disabled={!checked}
          aria-label={label}
          onChange={(event) => onValueChange(event.target.value)}
          onBlur={() => onCommit?.()}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              onCommit?.()
            }
          }}
          className="h-full w-[46px] bg-transparent px-1.5 text-center text-[13px] tabular-nums outline-none disabled:cursor-not-allowed [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
        />
        <span
          className="flex h-full w-[34px] shrink-0 items-center justify-center border-l border-line/80 text-[11.5px] tracking-[0.1em] text-muted/60"
          title={unit}
        >
          {unit}
        </span>
      </div>
    </div>
  )
}

export function Toggle({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean
  onChange: (next: boolean) => void
  label?: string
  disabled?: boolean
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        'relative inline-flex h-[20px] w-[36px] shrink-0 items-center rounded-full border transition-colors duration-200',
        'disabled:cursor-not-allowed disabled:opacity-40',
        checked ? 'border-accent/40 bg-accent' : 'border-line bg-line/70',
      )}
    >
      <span
        className={cn(
          'absolute h-[14px] w-[14px] rounded-full bg-white shadow-sm transition-transform duration-200 ease-[cubic-bezier(.22,1,.36,1)]',
          checked ? 'translate-x-[18px]' : 'translate-x-[3px]',
        )}
      />
    </button>
  )
}

/* ---------------- Badge ---------------- */

type Tone = 'neutral' | 'ok' | 'warn' | 'err' | 'accent'

const TONE: Record<Tone, string> = {
  neutral: 'border-line bg-elevated text-muted',
  ok: 'border-ok/25 bg-ok/10 text-ok',
  warn: 'border-warn/30 bg-warn/10 text-warn',
  err: 'border-err/30 bg-err/10 text-err',
  accent: 'border-accent/30 bg-accent/10 text-accent',
}

export function Badge({ tone = 'neutral', className, children }: { tone?: Tone; className?: string; children: ReactNode }) {
  return (
    <span
      className={cn(
        'inline-flex max-w-full items-center gap-1 truncate rounded-full border px-2 py-0.5 text-[12px] font-medium leading-5',
        TONE[tone],
        className,
      )}
    >
      {children}
    </span>
  )
}

/* ---------------- Dialog ---------------- */

export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  width = 'max-w-lg',
}: {
  open: boolean
  onClose: () => void
  title: string
  description?: string
  children?: ReactNode
  footer?: ReactNode
  width?: string
}) {
  useEffect(() => {
    if (!open) return undefined
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = previous
    }
  }, [open, onClose])

  if (!open) return null

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto p-3 sm:p-6">
      <div className="fixed inset-0 bg-black/45 backdrop-blur-[2px]" onClick={onClose} />
      <div
        role="dialog"
        aria-modal="true"
        className={cn('relative z-10 my-auto w-full max-w-[calc(100vw-1.5rem)] rounded-2xl border border-line bg-panel shadow-soft', width)}
      >
        <div className="flex items-start justify-between gap-3 border-b border-line px-4 py-3.5 sm:px-5">
          <div className="min-w-0">
            <h2 className="text-sm font-semibold tracking-tight">{title}</h2>
            {description && <p className="mt-1 text-xs leading-relaxed text-muted">{description}</p>}
          </div>
          <button onClick={onClose} className="shrink-0 rounded-md p-1 text-muted transition hover:bg-elevated hover:text-ink" aria-label="关闭">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="px-4 py-4 sm:px-5">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-line px-4 py-3 sm:px-5">{footer}</div>}
      </div>
    </div>,
    document.body,
  )
}

/* ---------------- Misc ---------------- */

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn('h-4 w-4 animate-spin text-muted', className)} />
}

export function Progress({ value, className }: { value: number; className?: string }) {
  return (
    <div className={cn('h-1.5 w-full overflow-hidden rounded-full bg-line/70', className)}>
      <div
        className="h-full rounded-full bg-accent transition-[width] duration-500"
        style={{ width: `${Math.min(Math.max(value, 0), 100)}%` }}
      />
    </div>
  )
}

export function EmptyState({
  icon,
  title,
  hint,
  action,
}: {
  icon?: ReactNode
  title: string
  hint?: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-14 text-center">
      {icon && <div className="rounded-2xl border border-line bg-elevated p-3 text-muted">{icon}</div>}
      <div>
        <p className="text-sm font-medium">{title}</p>
        {hint && <p className="mx-auto mt-1 max-w-sm text-xs leading-relaxed text-muted">{hint}</p>}
      </div>
      {action}
    </div>
  )
}

/* ---------------- Toast ---------------- */

type ToastKind = 'ok' | 'err' | 'info'
type ToastItem = { id: number; message: string; kind: ToastKind }

const ToastContext = createContext<{ push: (message: string, kind?: ToastKind) => void }>({ push: () => {} })

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])

  const push = useCallback((message: string, kind: ToastKind = 'info') => {
    const id = Date.now() + Math.random()
    setItems((prev) => [...prev.slice(-3), { id, message, kind }])
    window.setTimeout(() => setItems((prev) => prev.filter((item) => item.id !== id)), 4200)
  }, [])

  const value = useMemo(() => ({ push }), [push])

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-[min(92vw,380px)] flex-col gap-2">
        {items.map((item) => (
          <div
            key={item.id}
            className={cn(
              'pointer-events-auto rounded-lg border bg-panel px-4 py-3 text-xs shadow-soft animate-fade-in',
              item.kind === 'err' && 'border-err/40',
              item.kind === 'ok' && 'border-ok/40',
              item.kind === 'info' && 'border-line',
            )}
          >
            <div className="flex items-start gap-2">
              <span
                className={cn(
                  'mt-1 h-1.5 w-1.5 shrink-0 rounded-full',
                  item.kind === 'err' ? 'bg-err' : item.kind === 'ok' ? 'bg-ok' : 'bg-accent',
                )}
              />
              <span className="min-w-0 break-words leading-relaxed">{item.message}</span>
            </div>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast() {
  return useContext(ToastContext)
}