import { useEffect, useMemo, useRef, useState } from 'react'
import { Check, ChevronDown, Plus, X } from 'lucide-react'
import { cn } from '@/lib/utils'

/* 轻量下拉：输入即筛选，点选项选中；允许自由输入（allowCustom） */

function useOutside(open: boolean, onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const handler = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) onClose()
    }
    const esc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('mousedown', handler)
    document.addEventListener('keydown', esc)
    return () => {
      document.removeEventListener('mousedown', handler)
      document.removeEventListener('keydown', esc)
    }
  }, [open, onClose])
  return ref
}

export function Combobox({
  value,
  onChange,
  options,
  placeholder,
  allowCustom = true,
  emptyHint = '没有匹配项，可直接输入新值',
}: {
  value: string
  onChange: (value: string) => void
  options: string[]
  placeholder?: string
  allowCustom?: boolean
  emptyHint?: string
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const ref = useOutside(open, () => setOpen(false))

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    const list = keyword ? options.filter((item) => item.toLowerCase().includes(keyword)) : options
    return list.slice(0, 80)
  }, [options, query])

  const keyword = query.trim()

  return (
    <div className="relative min-w-0" ref={ref}>
      <div className="flex items-center">
        <input
          value={value}
          onChange={(event) => {
            onChange(event.target.value)
            setQuery(event.target.value)
            setOpen(true)
          }}
          onFocus={() => {
            setQuery('')
            setOpen(true)
          }}
          placeholder={placeholder}
          className="field pr-8"
          autoComplete="off"
        />
        <button
          type="button"
          aria-label="展开选项"
          className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-1 text-muted hover:text-ink"
          onClick={() => {
            setQuery('')
            setOpen((prev) => !prev)
          }}
        >
          <ChevronDown className={cn('h-3.5 w-3.5 transition', open && 'rotate-180')} />
        </button>
      </div>
      {open ? (
        <div className="absolute z-30 mt-1 max-h-56 w-full overflow-y-auto rounded-lg border border-line bg-panel p-1 shadow-lg">
          {filtered.length === 0 && !allowCustom ? (
            <p className="px-2 py-1.5 text-[12.5px] text-muted">{emptyHint}</p>
          ) : null}
          {filtered.map((item) => (
            <button
              key={item}
              type="button"
              onClick={() => {
                onChange(item)
                setOpen(false)
              }}
              className={cn(
                'flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-[13px] transition hover:bg-elevated',
                item === value && 'text-accent',
              )}
            >
              <span className="truncate">{item}</span>
              {item === value ? <Check className="h-3 w-3 shrink-0" /> : null}
            </button>
          ))}
          {allowCustom && keyword && !options.some((item) => item.toLowerCase() === keyword.toLowerCase()) ? (
            <button
              type="button"
              onClick={() => {
                onChange(keyword)
                setQuery('')
                setOpen(false)
              }}
              className="mt-0.5 flex w-full items-center gap-1.5 rounded-md border-t border-line/60 px-2 py-1.5 text-left text-[13px] text-accent transition hover:bg-elevated"
            >
              <Plus className="h-3 w-3" /> 使用「{keyword}」
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

export function MultiCombobox({
  values,
  onChange,
  options,
  placeholder = '选择或输入后回车添加',
  allowCustom = true,
  max = 3,
}: {
  values: string[]
  onChange: (values: string[]) => void
  options: string[]
  placeholder?: string
  allowCustom?: boolean
  max?: number
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const ref = useOutside(open, () => setOpen(false))

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    const list = keyword ? options.filter((item) => item.toLowerCase().includes(keyword)) : options
    return list.filter((item) => !values.includes(item)).slice(0, 80)
  }, [options, query, values])

  const keyword = query.trim()
  const full = values.length >= max

  function add(name: string) {
    const text = name.trim()
    if (!text || values.includes(text) || full) return
    onChange([...values, text])
    setQuery('')
  }

  return (
    <div className="relative min-w-0" ref={ref}>
      <div
        className="flex min-h-9 flex-wrap items-center gap-1 rounded-lg border border-line bg-elevated px-2 py-1 focus-within:border-accent/60"
        onClick={() => {
          if (!full) setOpen(true)
        }}
      >
        {values.map((name) => (
          <span
            key={name}
            className="inline-flex items-center gap-1 rounded-md bg-accent/10 px-1.5 text-[12.5px] leading-6 text-accent"
          >
            {name}
            <button
              type="button"
              aria-label={`移除 ${name}`}
              className="rounded hover:bg-accent/20"
              onClick={(event) => {
                event.stopPropagation()
                onChange(values.filter((item) => item !== name))
              }}
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
        {!full ? (
          <input
            value={query}
            onChange={(event) => {
              setQuery(event.target.value)
              setOpen(true)
            }}
            onFocus={() => setOpen(true)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                if (keyword) {
                  if (!allowCustom && !options.includes(keyword)) return
                  add(keyword)
                }
              }
              if (event.key === 'Backspace' && !query && values.length > 0) {
                onChange(values.slice(0, -1))
              }
            }}
            placeholder={values.length === 0 ? placeholder : ''}
            className="h-6 min-w-[4rem] flex-1 bg-transparent px-1 text-[13px] outline-none placeholder:text-muted/70"
            autoComplete="off"
          />
        ) : (
          <span className="px-1 text-[12px] text-muted/70">最多选 {max} 个</span>
        )}
      </div>
      {open ? (
        <div className="absolute z-30 mt-1 max-h-56 w-full overflow-y-auto rounded-lg border border-line bg-panel p-1 shadow-lg">
          {filtered.length === 0 && !(allowCustom && keyword) ? (
            <p className="px-2 py-1.5 text-[12.5px] text-muted">没有更多可选项</p>
          ) : null}
          {filtered.map((item) => (
            <button
              key={item}
              type="button"
              disabled={full}
              onClick={() => add(item)}
              className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-[13px] transition hover:bg-elevated disabled:opacity-45"
            >
              <span className="truncate">{item}</span>
              <Plus className="h-3 w-3 shrink-0 text-muted" />
            </button>
          ))}
          {allowCustom && keyword && !options.includes(keyword) ? (
            <button
              type="button"
              disabled={full}
              onClick={() => add(keyword)}
              className="mt-0.5 flex w-full items-center gap-1.5 rounded-md border-t border-line/60 px-2 py-1.5 text-left text-[13px] text-accent transition hover:bg-elevated disabled:opacity-45"
            >
              <Plus className="h-3 w-3" /> 添加「{keyword}」
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}