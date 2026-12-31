import type { ReactNode } from 'react'

/** 页面标题区：资源库 / 详情页的「眉标 + 标题 + 说明」样式，其它页面共用同一套。 */
export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string
  title: string
  description?: string
  actions?: ReactNode
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        <div className="text-[12px] font-medium uppercase tracking-[0.18em] text-muted">{eyebrow}</div>
        <h1 className="mt-1 text-[26px] font-semibold leading-8 tracking-tight sm:text-3xl">{title}</h1>
        {description ? <p className="mt-1 text-sm text-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  )
}