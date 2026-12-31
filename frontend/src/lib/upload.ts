import { api } from '@/lib/api'
import { sha256HexBytes } from '@/lib/sha256'

/** 分片上传：8 MiB 一片、同时 2 片，支持进度回调与取消。 */
const CHUNK_SIZE = 8 * 1024 * 1024
const CONCURRENCY = 2

export interface UploadProgress {
  uploaded: number
  total: number
  percent: number
  stage: 'init' | 'uploading' | 'assembling' | 'done'
}

export interface UploadResult {
  path: string
  size: number
  sha256: string
}

/**
 * 分片校验和。
 *
 * 优先用 WebCrypto；但它只在安全上下文（https / localhost）里存在——
 * 用 NAS 的局域网地址走 http 访问时 `crypto.subtle` 是 undefined，
 * 直接调用会报 "Cannot read properties of undefined (reading 'digest')"。
 * 这时退回纯 JS 实现（同样的 SHA-256）。
 */
async function sha256Hex(data: ArrayBuffer): Promise<string> {
  const subtle = globalThis.crypto?.subtle
  if (subtle?.digest) {
    const digest = await subtle.digest('SHA-256', data)
    return Array.from(new Uint8Array(digest))
      .map((byte) => byte.toString(16).padStart(2, '0'))
      .join('')
  }
  return sha256HexBytes(new Uint8Array(data))
}

export async function uploadFile(
  file: File,
  options: {
    onProgress?: (progress: UploadProgress) => void
    signal?: AbortSignal
  } = {},
): Promise<UploadResult> {
  const { onProgress, signal } = options
  const total = file.size

  if (total === 0) throw new Error('文件为空')

  onProgress?.({ uploaded: 0, total, percent: 0, stage: 'init' })

  const init = await api.post<{
    upload_id: string
    received_chunks: number[]
    total_chunks: number
    chunk_size: number
  }>('/uploads', { file_name: file.name, size: total, chunk_size: CHUNK_SIZE })

  const received = new Set(init.received_chunks)
  const indexes: number[] = []
  for (let index = 0; index < init.total_chunks; index += 1) {
    if (!received.has(index)) indexes.push(index)
  }

  let uploaded = received.size * init.chunk_size
  if (uploaded > total) uploaded = total
  onProgress?.({ uploaded, total, percent: (uploaded / total) * 100, stage: 'uploading' })

  let cursor = 0
  let cancelled = false

  async function worker() {
    while (cursor < indexes.length) {
      if (signal?.aborted) {
        cancelled = true
        return
      }
      const index = indexes[cursor]
      cursor += 1
      const start = index * init.chunk_size
      const end = Math.min(start + init.chunk_size, total)
      const blob = file.slice(start, end)
      const buffer = await blob.arrayBuffer()
      await api.putBinary(`/uploads/${init.upload_id}/chunks/${index}`, blob, {
        'X-Chunk-Sha256': await sha256Hex(buffer),
      })
      uploaded += end - start
      onProgress?.({
        uploaded,
        total,
        percent: Math.min(100, (uploaded / total) * 100),
        stage: 'uploading',
      })
    }
  }

  try {
    await Promise.all(Array.from({ length: Math.min(CONCURRENCY, indexes.length || 1) }, () => worker()))
    if (cancelled) throw new Error('已取消')
    onProgress?.({ uploaded: total, total, percent: 100, stage: 'assembling' })
    const done = await api.post<UploadResult>(`/uploads/${init.upload_id}/complete`)
    onProgress?.({ uploaded: total, total, percent: 100, stage: 'done' })
    return done
  } catch (error) {
    if (signal?.aborted || cancelled) {
      await api.del(`/uploads/${init.upload_id}`).catch(() => undefined)
    }
    throw error
  }
}