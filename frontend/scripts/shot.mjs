/**
 * 本地视觉检查脚本（开发用，不进镜像）：登录后对页面截图，方便核对版式。
 * 用法：node scripts/shot.mjs [baseUrl] [outDir]
 */
import puppeteer from 'puppeteer-core'
import { mkdirSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'

const BASE = process.argv[2] ?? 'http://127.0.0.1:8077'
const OUT = resolve(process.argv[3] ?? '../../.shots')
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'

const login = await fetch(`${BASE}/api/auth/login`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ username: 'admin', password: 'admin12345' }),
})
if (!login.ok) throw new Error(`login failed: ${login.status}`)
const { token } = await login.json()

const apps = await fetch(`${BASE}/api/apps?page_size=20`, { headers: { Authorization: `Bearer ${token}` } }).then((r) => r.json())
const detailed = apps.items.find((app) => app.icon_path && app.artifact_count <= 2) ?? apps.items[0]

const targets = [
  ['library', '/', 'dark'],
  ['library-light', '/', 'light'],
  ['app-detail', `/apps/${detailed.id}`, 'dark'],
  ['logs-ops', '/jobs', 'dark'],
  ['duplicates', '/duplicates', 'dark'],
  ['library-tag', '/?tag=VPN', 'dark'],
  ['logs-system', '/jobs', 'dark', { click: '系统日志' }],
  ['settings-ui', '/settings#ui', 'dark'],
  ['settings-sources', '/settings#sources', 'dark'],
  ['settings-naming', '/settings#naming', 'dark'],
]

mkdirSync(OUT, { recursive: true })
const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: 'new',
  args: ['--no-sandbox', '--hide-scrollbars'],
})
const errors = []

for (const [name, path, theme, opts] of targets) {
  const page = await browser.newPage()
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(`${name}: ${msg.text()}`)
  })
  page.on('pageerror', (err) => errors.push(`${name}: ${err.message}`))
  await page.setViewport({ width: 1600, height: 1000, deviceScaleFactor: 1 })
  await page.setCookie({ name: 'appm_session', value: token, domain: '127.0.0.1', path: '/' })
  // theme 是查询参数，hash 必须留在最后
  const [pathAndQuery, hash] = path.split('#')
  const [pathname, query] = pathAndQuery.split('?')
  // 已有 query 参数要保留：直接拼 ?theme= 会变成 tag=VPN?theme=dark
  const search = new URLSearchParams(query ?? '')
  search.set('theme', theme)
  const url = `${BASE}${pathname}?${search.toString()}${hash ? `#${hash}` : ''}`
  await page.goto(url, { waitUntil: 'networkidle0' })
  await new Promise((r) => setTimeout(r, 1100))
  if (opts?.click) {
    await page.evaluate((label) => {
      const btn = Array.from(document.querySelectorAll('button')).find((b) => b.textContent.trim() === label)
      btn?.click()
    }, opts.click)
    await new Promise((r) => setTimeout(r, 800))
  }
  await page.screenshot({ path: `${OUT}/${name}.png` })
  const info = await page.evaluate(() => ({
    scrollHeight: document.body.scrollHeight,
    cards: document.querySelectorAll('main button').length,
    text: document.body.innerText.slice(0, 120).replace(/\s+/g, ' '),
  }))
  console.log(name, JSON.stringify(info))
  await page.close()
}

await browser.close()
writeFileSync(`${OUT}/console-errors.txt`, errors.length ? errors.join('\n') : '(none)')
console.log('console errors:', errors.length)
