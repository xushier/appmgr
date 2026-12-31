import { Link } from 'react-router-dom'
import { useAccent } from '@/lib/accent'
import type { AppSummary } from '@/lib/types'
import { formatSize, relativeTime } from '@/lib/utils'
import { AppIcon } from '@/components/AppIcon'
import { PlatformIcon } from '@/components/PlatformIcon'
import { Badge } from '@/components/ui'

/**
 * 资源库卡片（列表页卡片视图 / 详情页相关推荐共用）。
 * `reason` 可选：相关推荐时替代更新时间显示推荐理由。
 */
export function AppCard({ app, reason }: { app: AppSummary; reason?: string }) {
  const accent = useAccent(app)
  return (
    <Link
      to={`/apps/${app.id}`}
      className="card group relative flex flex-col overflow-hidden p-2.5 transition-transform duration-200 hover:-translate-y-0.5 hover:shadow-soft"
      // 卡片色调取图标主色：左上角一层淡色，向右下淡出
      style={{ backgroundImage: `linear-gradient(150deg, ${accent.tint} 0%, transparent 58%)` }}
    >
      <div className="flex items-start gap-2.5">
        <AppIcon app={app} size="sm" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1">
            <h2
              className="line-clamp-1 flex-1 text-[14px] font-semibold leading-5 tracking-tight group-hover:text-accent"
              title={app.name}
            >
              {app.name}
            </h2>
            {app.low_confidence_count > 0 ? (
              <Badge tone="warn" className="shrink-0 px-1.5 text-[11.5px] leading-4">
                待确认
              </Badge>
            ) : null}
          </div>
          <p className="mt-0.5 truncate text-[12px] text-muted">{app.developer || '未知开发商'}</p>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1">
        {app.platforms.slice(0, 3).map((value) => (
          <span
            key={value}
            className="inline-flex h-[18px] w-[18px] items-center justify-center rounded-md border border-line/60 bg-elevated/70 text-muted"
          >
            <PlatformIcon platform={value} size="xs" />
          </span>
        ))}
        {app.app_group ? (
          <span className="rounded-md border border-line/60 px-1.5 text-[11.5px] leading-[17px] text-muted">
            {app.app_group}
          </span>
        ) : null}
        {app.tags
          .filter((name) => name !== app.app_group)
          .slice(0, 2)
          .map((name) => (
            <span
              key={name}
              className="rounded px-1.5 text-[11.5px] leading-[17px]"
              style={{ background: accent.tint, color: accent.text }}
            >
              {name}
            </span>
          ))}
        <span className="num ml-auto shrink-0 text-[12px] text-muted">
          {app.latest_version_label ? `v${app.latest_version_label}` : ''}
        </span>
      </div>

      <div className="mt-auto">
        <div className="mt-2 flex items-center justify-between gap-2 border-t border-line/60 pt-1.5 text-[12px] text-muted">
          <span className="truncate" title={reason}>
            {reason || relativeTime(app.updated_at)}
          </span>
          <span className="num shrink-0">
            {formatSize(app.total_size)} · {app.artifact_count} 个文件
          </span>
        </div>
      </div>
    </Link>
  )
}