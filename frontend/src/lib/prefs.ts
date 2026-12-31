import { useCallback, useEffect, useState } from 'react'

/** 界面偏好：放在浏览器本地，换设备不影响别人；设置页里可改。 */
export interface UiPrefs {
  /** 页面是否铺满整宽 */
  width: 'full' | 'centered'
  /** 资源库浏览方式：懒加载（滚动加载）或分页 */
  browse: 'lazy' | 'paged'
  /** 分页模式下每页数量；懒加载模式下是每批数量 */
  pageSize: number
  /** 卡片视图每行数量由 CSS 决定，这里控制卡片信息密度 */
  cardDensity: 'comfortable' | 'compact'
}

const KEY = 'appm-ui-prefs'

const DEFAULTS: UiPrefs = {
  width: 'full',
  browse: 'lazy',
  pageSize: 60,
  cardDensity: 'comfortable',
}

function read(): UiPrefs {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return DEFAULTS
    const parsed = JSON.parse(raw) as Partial<UiPrefs>
    return {
      width: parsed.width === 'centered' ? 'centered' : 'full',
      browse: parsed.browse === 'paged' ? 'paged' : 'lazy',
      pageSize: clampSize(parsed.pageSize),
      cardDensity: parsed.cardDensity === 'compact' ? 'compact' : 'comfortable',
    }
  } catch {
    return DEFAULTS
  }
}

function clampSize(value: unknown): number {
  const size = Number(value)
  if (!Number.isFinite(size)) return DEFAULTS.pageSize
  return Math.min(200, Math.max(12, Math.round(size)))
}

const listeners = new Set<() => void>()

export function useUiPrefs() {
  const [prefs, setPrefs] = useState<UiPrefs>(read)

  useEffect(() => {
    const notify = () => setPrefs(read())
    listeners.add(notify)
    window.addEventListener('storage', notify)
    return () => {
      listeners.delete(notify)
      window.removeEventListener('storage', notify)
    }
  }, [])

  const update = useCallback((patch: Partial<UiPrefs>) => {
    const next = { ...read(), ...patch }
    next.pageSize = clampSize(next.pageSize)
    localStorage.setItem(KEY, JSON.stringify(next))
    listeners.forEach((fn) => fn())
  }, [])

  return { prefs, update, reset: () => update(DEFAULTS) }
}