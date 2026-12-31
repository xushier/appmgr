import { useCallback, useRef, useState } from 'react'
import { CloudUpload, FileUp, X } from 'lucide-react'
import { uploadFile, type UploadProgress } from '@/lib/upload'
import { cn, formatSize } from '@/lib/utils'
import { Button, Dialog, Progress, useToast } from '@/components/ui'

type Item = {
  id: string
  file: File
  progress: UploadProgress
  state: 'waiting' | 'uploading' | 'done' | 'error' | 'canceled'
  error?: string
}

const EMPTY: UploadProgress = { uploaded: 0, total: 0, percent: 0, stage: 'init' }

export function UploadDialog({
  open,
  onClose,
  onUploaded,
}: {
  open: boolean
  onClose: () => void
  onUploaded: () => void
}) {
  const { push } = useToast()
  const [items, setItems] = useState<Item[]>([])
  const [dragging, setDragging] = useState(false)
  const [busy, setBusy] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)
  const abortRef = useRef<AbortController | null>(null)

  const addFiles = useCallback((files: FileList | File[]) => {
    const next = Array.from(files).map((file) => ({
      id: `${file.name}-${file.size}-${Math.random().toString(36).slice(2, 8)}`,
      file,
      progress: { ...EMPTY, total: file.size },
      state: 'waiting' as const,
    }))
    setItems((prev) => [...prev, ...next])
  }, [])

  const update = (id: string, patch: Partial<Item>) => {
    setItems((prev) => prev.map((item) => (item.id === id ? { ...item, ...patch } : item)))
  }

  async function start() {
    const pending = items.filter((item) => item.state === 'waiting' || item.state === 'error')
    if (pending.length === 0) return
    setBusy(true)
    const controller = new AbortController()
    abortRef.current = controller

    for (const item of pending) {
      if (controller.signal.aborted) {
        update(item.id, { state: 'canceled' })
        continue
      }
      update(item.id, { state: 'uploading', progress: { ...EMPTY, total: item.file.size } })
      try {
        await uploadFile(item.file, {
          signal: controller.signal,
          onProgress: (progress) => update(item.id, { progress }),
        })
        update(item.id, { state: 'done' })
      } catch (error) {
        update(item.id, {
          state: controller.signal.aborted ? 'canceled' : 'error',
          error: error instanceof Error ? error.message : '上传失败',
        })
      }
    }

    setBusy(false)
    abortRef.current = null
    const failed = items.filter((item) => item.state === 'error').length
    push(failed ? '部分文件上传失败，可重试' : '上传完成，已加入扫描队列', failed ? 'err' : 'ok')
    onUploaded()
  }

  function cancelAll() {
    abortRef.current?.abort()
    setItems((prev) => prev.map((item) => (item.state === 'uploading' ? { ...item, state: 'canceled' } : item)))
  }

  function close() {
    if (busy) return
    setItems([])
    onClose()
  }

  const totalBytes = items.reduce((sum, item) => sum + item.file.size, 0)
  const finished = items.filter((item) => item.state === 'done').length

  return (
    <Dialog
      open={open}
      onClose={close}
      title="上传安装包"
      description="文件会先进入待整理，再自动进入扫描队列。支持断点续传与大文件。"
      footer={
        <>
          {busy ? (
            <Button variant="danger" onClick={cancelAll}>
              取消上传
            </Button>
          ) : (
            <Button variant="ghost" onClick={close}>
              关闭
            </Button>
          )}
          <Button variant="primary" loading={busy} disabled={items.length === 0} onClick={() => void start()}>
            <CloudUpload className="h-3.5 w-3.5" />
            {finished === items.length && items.length > 0 ? '全部完成' : '开始上传'}
          </Button>
        </>
      }
    >
      <div
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault()
          setDragging(false)
          if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files)
        }}
        onClick={() => inputRef.current?.click()}
        className={cn(
          'flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed px-4 py-6 text-center transition',
          dragging ? 'border-accent/60 bg-accent/5' : 'border-line bg-elevated/60 hover:border-accent/40',
        )}
      >
        <FileUp className="h-5 w-5 text-muted" />
        <p className="text-[13px] font-medium">拖拽文件到这里，或点击选择</p>
        <p className="text-[12px] text-muted">可多选；分片 8 MiB，最多两个分片并发</p>
        <input
          ref={inputRef}
          type="file"
          multiple
          className="hidden"
          onChange={(event) => {
            if (event.target.files?.length) addFiles(event.target.files)
            event.target.value = ''
          }}
        />
      </div>

      {items.length > 0 && (
        <div className="mt-3 space-y-1.5">
          <div className="flex items-center justify-between text-[12px] text-muted">
            <span>
              {items.length} 个文件 · {formatSize(totalBytes)}
            </span>
            <button className="text-accent hover:underline" onClick={() => setItems([])} disabled={busy}>
              清空列表
            </button>
          </div>
          <div className="max-h-[46vh] space-y-1.5 overflow-y-auto pr-0.5">
            {items.map((item) => (
              <div key={item.id} className="rounded-lg border border-line bg-panel px-2.5 py-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-[13px]" title={item.file.name}>
                    {item.file.name}
                  </span>
                  <span className="num shrink-0 text-[12px] text-muted">{formatSize(item.file.size)}</span>
                  <button
                    onClick={() => setItems((prev) => prev.filter((row) => row.id !== item.id))}
                    disabled={item.state === 'uploading'}
                    className="shrink-0 rounded p-0.5 text-muted transition hover:text-err disabled:opacity-30"
                    aria-label="移除"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
                <div className="mt-1.5 flex items-center gap-2">
                  <Progress
                    value={item.state === 'done' ? 100 : item.progress.percent}
                    className="h-1"
                  />
                  <span
                    className={cn(
                      'num w-16 shrink-0 text-right text-[11.5px]',
                      item.state === 'error' ? 'text-err' : item.state === 'done' ? 'text-ok' : 'text-muted',
                    )}
                  >
                    {item.state === 'done'
                      ? '已完成'
                      : item.state === 'error'
                        ? '失败'
                        : item.state === 'canceled'
                          ? '已取消'
                          : item.progress.stage === 'assembling'
                            ? '合并中'
                            : `${Math.round(item.progress.percent)}%`}
                  </span>
                </div>
                {item.error && <p className="mt-0.5 truncate text-[11.5px] text-err">{item.error}</p>}
              </div>
            ))}
          </div>
        </div>
      )}
    </Dialog>
  )
}