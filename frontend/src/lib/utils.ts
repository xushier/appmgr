import { clsx, type ClassValue } from 'clsx'

export function cn(...inputs: ClassValue[]) {
  return clsx(inputs)
}

export function formatSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '-'
  if (bytes === 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let value = bytes
  let index = 0
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024
    index += 1
  }
  const digits = value >= 100 || index === 0 ? 0 : value >= 10 ? 1 : 2
  return `${value.toFixed(digits)} ${units[index]}`
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '-'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '-'
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return '从未'
  const diff = Date.now() - new Date(iso).getTime()
  const minutes = Math.floor(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  const days = Math.floor(hours / 24)
  if (days < 30) return `${days} 天前`
  return formatTime(iso)
}

const AVATAR_COLORS = [
  'from-sky-500/80 to-blue-600/80',
  'from-violet-500/80 to-fuchsia-600/80',
  'from-emerald-500/80 to-teal-600/80',
  'from-amber-500/80 to-orange-600/80',
  'from-rose-500/80 to-red-600/80',
  'from-indigo-500/80 to-purple-600/80',
]

export function avatarGradient(name: string): string {
  let hash = 0
  for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) >>> 0
  return AVATAR_COLORS[hash % AVATAR_COLORS.length]
}

export function initials(name: string): string {
  const trimmed = name.trim()
  if (!trimmed) return '?'
  const words = trimmed.split(/[\s\-_./]+/).filter(Boolean)
  if (words.length > 1) {
    return (words[0][0] + words[1][0]).toUpperCase()
  }
  const compact = trimmed.replace(/[^0-9A-Za-z\u4e00-\u9fff]/g, '')
  return (compact || trimmed).slice(0, 2).toUpperCase()
}

export function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text)
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.select()
  document.execCommand('copy')
  area.remove()
  return Promise.resolve()
}
/**
 * 路径显示：把内部目录名换成人话。
 * inbox → 待整理，Z → 软件库；其余原样。
 */
export function displayPath(path: string | null | undefined): string {
  if (!path) return '-'
  const normalized = path.replace(/\\/g, '/')
  if (normalized === 'inbox') return '待整理'
  if (normalized.startsWith('inbox/')) return `待整理/${normalized.slice(6)}`
  if (normalized === 'Z') return '软件库'
  if (normalized.startsWith('Z/')) return `软件库/${normalized.slice(2)}`
  return normalized
}

/** 只取路径末尾两段，日志里阅读更舒服 */
export function shortDisplayPath(path: string | null | undefined, depth = 2): string {
  const full = displayPath(path)
  if (full === '-') return full
  const parts = full.split('/')
  return parts.length <= depth ? full : `…/${parts.slice(-depth).join('/')}`
}
