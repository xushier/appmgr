import { useEffect, useState } from 'react'

export interface Accent {
  h: number
  s: number
  /** 主色（用于 1px 描边/小色块） */
  color: string
  /** 浅底（用于 chip 背景） */
  tint: string
  /** 更浅的一层（用于大面积铺底） */
  soft: string
  /** 描边用的半透明主色 */
  edge: string
  /** 图标/头像渐变 */
  grad: string
  /** 与当前主题正文色混合后的文字色，保证浅色/深色主题都能看清 */
  text: string
  /** 更实的文字色（用于需要强调的数值） */
  textStrong: string
}

const cache = new Map<string, { h: number; s: number } | null>()

function hashHue(seed: string): number {
  let hash = 0
  for (let i = 0; i < seed.length; i += 1) hash = (hash * 31 + seed.charCodeAt(i)) >>> 0
  return hash % 360
}

function toAccent(h: number, s: number): Accent {
  const sat = Math.min(78, Math.max(42, s))
  const hue = Math.round(((h % 360) + 360) % 360)
  const mid = `hsl(${hue} ${Math.round(sat)}% 54%)`
  return {
    h: hue,
    s: Math.round(sat),
    color: mid,
    tint: `hsl(${hue} ${Math.round(sat)}% 54% / 0.13)`,
    soft: `hsl(${hue} ${Math.round(sat)}% 54% / 0.06)`,
    edge: `hsl(${hue} ${Math.round(sat)}% 54% / 0.32)`,
    text: `color-mix(in srgb, ${mid} 55%, hsl(var(--ink)))`,
    textStrong: `color-mix(in srgb, ${mid} 78%, hsl(var(--ink)))`,
    grad: `linear-gradient(145deg, hsl(${hue} ${Math.round(sat)}% 60%) 0%, hsl(${(hue + 28) % 360} ${Math.round(
      sat * 0.92,
    )}% 44%) 100%)`,
  }
}

function rgbToHsl(r: number, g: number, b: number): { h: number; s: number; l: number } {
  const rr = r / 255
  const gg = g / 255
  const bb = b / 255
  const max = Math.max(rr, gg, bb)
  const min = Math.min(rr, gg, bb)
  const l = (max + min) / 2
  if (max === min) return { h: 0, s: 0, l }
  const d = max - min
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min)
  let h = 0
  if (max === rr) h = ((gg - bb) / d) % 6
  else if (max === gg) h = (bb - rr) / d + 2
  else h = (rr - gg) / d + 4
  return { h: h * 60, s, l }
}

/** 从图标里取一个“能当主题色用”的颜色：按色相分桶、按饱和度加权。 */
export async function sampleIcon(url: string): Promise<{ h: number; s: number } | null> {
  if (cache.has(url)) return cache.get(url) ?? null

  const result = await new Promise<{ h: number; s: number } | null>((resolve) => {
    const image = new Image()
    image.crossOrigin = 'anonymous'
    image.decoding = 'async'
    const done = (value: { h: number; s: number } | null) => resolve(value)

    image.onload = () => {
      try {
        const size = 24
        const canvas = document.createElement('canvas')
        canvas.width = size
        canvas.height = size
        const ctx = canvas.getContext('2d', { willReadFrequently: true })
        if (!ctx) return done(null)
        ctx.drawImage(image, 0, 0, size, size)
        const { data } = ctx.getImageData(0, 0, size, size)

        const buckets = new Map<number, { weight: number; hx: number; hy: number; s: number }>()
        for (let i = 0; i < data.length; i += 4) {
          const alpha = data[i + 3] / 255
          if (alpha < 0.6) continue
          const { h, s, l } = rgbToHsl(data[i], data[i + 1], data[i + 2])
          if (s < 0.16 || l < 0.12 || l > 0.9) continue
          const key = Math.round(h / 20) % 18
          const weight = s * (1 - Math.abs(l - 0.55) * 0.9)
          const bucket = buckets.get(key)
          const rad = (h * Math.PI) / 180
          if (bucket) {
            bucket.weight += weight
            bucket.hx += Math.cos(rad) * weight
            bucket.hy += Math.sin(rad) * weight
            bucket.s += s * weight
          } else {
            buckets.set(key, {
              weight,
              hx: Math.cos(rad) * weight,
              hy: Math.sin(rad) * weight,
              s: s * weight,
            })
          }
        }

        let best: { weight: number; hx: number; hy: number; s: number } | null = null
        for (const bucket of buckets.values()) {
          if (!best || bucket.weight > best.weight) best = bucket
        }
        if (!best || best.weight <= 0) return done(null)
        const hue = (Math.atan2(best.hy, best.hx) * 180) / Math.PI
        done({ h: (hue + 360) % 360, s: Math.round((best.s / best.weight) * 100) })
      } catch {
        done(null)
      }
    }
    image.onerror = () => done(null)
    image.src = url
  })

  cache.set(url, result)
  return result
}

/**
 * 应用强调色：优先从图标取色，取不到就按名字派生一个稳定的色相。
 * 返回值只用于装饰（描边、浅底、渐变），不用于正文文字，避免对比度问题。
 */
export function useAccent(app: { id: number; name: string; icon_path: string | null }): Accent {
  const url = app.icon_path ? `/api/apps/${app.id}/icon?v=${encodeURIComponent(app.icon_path)}` : null
  const [accent, setAccent] = useState<Accent>(() => {
    if (url && cache.get(url)) {
      const hit = cache.get(url)
      if (hit) return toAccent(hit.h, hit.s)
    }
    return toAccent(hashHue(app.name), 58)
  })

  useEffect(() => {
    if (!url) {
      setAccent(toAccent(hashHue(app.name), 58))
      return undefined
    }
    let alive = true
    void sampleIcon(url).then((sample) => {
      if (!alive) return
      setAccent(sample ? toAccent(sample.h, Math.max(sample.s, 48)) : toAccent(hashHue(app.name), 58))
    })
    return () => {
      alive = false
    }
  }, [url, app.name])

  return accent
}