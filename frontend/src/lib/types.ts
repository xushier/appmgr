export interface SystemLog {
  seq: number
  time: string
  level: string
  logger: string
  message: string
  thread: string
}

export type Role = 'admin' | 'user'

export interface CurrentUser {
  id: number
  username: string
  role: Role
  permissions: Record<string, boolean>
  effective_permissions: string[]
  is_active: boolean
  created_at: string | null
  last_login_at: string | null
}

export interface SetupStatus {
  initialized: boolean
  mount_root: string
  layout: Record<string, string>
  mount_writable: boolean
  schema_revision: string | null
  sync_scope: { inbox: boolean; library: boolean }
  trash_retention_days: number
}

export interface TagCount {
  id: number
  name: string
  color: string | null
  count: number
}

export interface RelatedApp extends AppSummary {
  reason: string
  score: number
  platforms: string[]
}

export interface AppSummary {
  id: number
  name: string
  sort_name: string
  developer: string | null
  app_group: string | null
  description: string | null
  note: string | null
  icon_path: string | null
  latest_version_label: string | null
  artifact_count: number
  total_size: number
  target_dir: string | null
  tags: string[]
  platforms: string[]
  categories: string[]
  dirty_count: number
  missing_count: number
  low_confidence_count: number
  created_at: string | null
  updated_at: string | null
}

export interface FacetItem {
  value: string
  label: string
  count: number
}

export interface AppFacets {
  total: number
  groups: FacetItem[]
  tags: FacetItem[]
  categories: FacetItem[]
}

export interface LibraryStats {
  apps: number
  artifacts: number
  total_size: number
  dirty: number
  missing: number
  low_confidence: number
  pending_jobs: number
  groups: { name: string; count: number }[]
  platforms: { name: string; count: number }[]
}

export interface FileInfo {
  id: number
  path: string
  original_name: string
  ext: string
  size: number
  mtime: number
  sha256: string | null
  parse_status: string
  dedup_state: string
  missing: boolean
}

export interface Artifact {
  id: number
  app_id: number
  version_id: number | null
  category: string
  category_label?: string
  platform: string | null
  arch: string | null
  item_name: string | null
  credit: string | null
  origin: string | null
  variant: string | null
  version_label: string | null
  note: string | null
  source_url: string | null
  metadata: Record<string, unknown>
  confidence: number
  recognized_by: string
  status: string
  naming_dirty: boolean
  from_inbox: boolean
  display_name: string
  entry_type: string
  file: FileInfo | null
  created_at: string | null
  updated_at: string | null
}

export interface VersionInfo {
  id: number
  label: string
  channel: string
  is_latest: boolean
  release_date: string | null
}

export interface AppDetail extends AppSummary {
  artifacts: Artifact[]
  versions: VersionInfo[]
}

export interface JobOperation {
  id: number
  action: string
  target_type: string
  target_id: number
  status: string
  message: string | null
  before: { path?: string; [key: string]: unknown } | null
  after: { path?: string; [key: string]: unknown } | null
  created_at: string | null
  finished_at: string | null
}

export interface Job {
  id: number
  type: string
  status: 'pending' | 'running' | 'success' | 'failed' | 'canceled'
  priority: number
  progress: number
  total: number
  error: string | null
  attempts: number
  max_attempts: number
  available_at: string | null
  claimed_by: string | null
  payload: Record<string, unknown>
  result: { stats?: Record<string, number>; [key: string]: unknown } | null
  before: string | null
  after: string | null
  operations: JobOperation[]
  duration_ms: number | null
  created_by: number | null
  created_at: string | null
  started_at: string | null
  finished_at: string | null
}

export interface Source {
  id: number
  name: string
  path: string
  is_active: boolean
  auto_rename: boolean
  auto_organize: boolean
  confidence_threshold: number
  category_filters: string[]
  z_imported_at: string | null
  auto_scan: boolean
  scan_interval_minutes: number
  watch_enabled: boolean
  stability_seconds: number
  last_scan_at: string | null
  last_watch_at: string | null
  pending_candidates: number
  sync_scope: { inbox: boolean; library: boolean }
}

export interface StorageStatus {
  mount_root: string
  layout: Record<string, string>
  writable: boolean
  mount_writable: boolean
  disk: { total: number; used: number; free: number }
  sync_scope: { inbox: boolean; library: boolean }
  trash_mode: 'hardlink' | 'move'
  schema_revision: string | null
}

export interface ShareLink {
  id: number
  token: string
  artifact_id: number
  has_password: boolean
  expires_at: string | null
  max_downloads: number | null
  download_count: number
  revoked_at: string | null
  url: string | null
  created_at: string | null
}

export interface TrashItem extends Artifact {
  app_name: string | null
  retention_days_left: number | null
}

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export interface MetaOptions {
  categories: string[]
  platforms: string[]
  archs: string[]
  channels: string[]
  placeholders: string[]
  filename_templates: Record<string, string>
  dir_templates: Record<string, string>
  app_root_template: string
  template_defaults: {
    filename_templates: Record<string, string>
    dir_templates: Record<string, string>
    app_root_template: string
  }
  error_codes: string[]
  trash_mode: string
  parse: { timeout_seconds: number; '7z': string | null }
  max_upload_mb: number
}

export interface SettingsGroups {
  naming: Record<string, unknown>
  scan: Record<string, unknown>
  trash: Record<string, unknown>
  share: Record<string, unknown>
  dedup: Record<string, unknown>
  ai: Record<string, unknown>
  system: Record<string, unknown>
}

export const CATEGORY_LABELS: Record<string, string> = {
  official_installer: '官方安装包',
  official_portable: '官方绿色',
  third_party_portable: '第三方绿色',
  cracked: '破解',
  plugin: '插件',
  skin: '皮肤',
  auxiliary: '辅助',
  other: '其他',
}

export const PLATFORM_LABELS: Record<string, string> = {
  windows: 'Windows',
  macos: 'macOS',
  linux: 'Linux',
  android: 'Android',
  ios: 'iOS',
  universal: '通用',
}

export const JOB_LABELS: Record<string, string> = {
  scan_inbox: '扫描待整理',
  scan_source: '扫描来源',
  reconcile_library: '对账',
  import_library: '导入软件库',
  parse_file: '解析文件',
  rename_artifact: '重命名',
  organize_artifact: '整理',
  check_link: '检查链接',
  purge_trash: '清理回收站',
  dedup_cleanup: '去重清理',
  ai_recognize: 'AI 识别',
  ai_classify: 'AI 分类',
}