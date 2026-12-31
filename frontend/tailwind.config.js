/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: 'hsl(var(--bg))',
        panel: 'hsl(var(--panel))',
        elevated: 'hsl(var(--elevated))',
        line: 'hsl(var(--line))',
        ink: 'hsl(var(--ink))',
        muted: 'hsl(var(--muted))',
        accent: 'hsl(var(--accent))',
        'accent-ink': 'hsl(var(--accent-ink))',
        ok: 'hsl(var(--ok))',
        warn: 'hsl(var(--warn))',
        err: 'hsl(var(--err))',
      },
      borderRadius: { xl: '12px', '2xl': '16px' },
      // 全站统一一套字体：西文走系统 UI 字体，中文走苹方/微软雅黑/思源
      fontFamily: {
        sans: [
          '-apple-system',
          'BlinkMacSystemFont',
          '"Segoe UI Variable Text"',
          '"Segoe UI"',
          '"PingFang SC"',
          '"Hiragino Sans GB"',
          '"Microsoft YaHei UI"',
          '"Microsoft YaHei"',
          '"Source Han Sans SC"',
          '"Noto Sans SC"',
          'system-ui',
          'sans-serif',
        ],
        mono: ['"JetBrains Mono"', '"Cascadia Mono"', 'Consolas', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      boxShadow: {
        soft: '0 1px 2px hsl(var(--shadow) / .06), 0 8px 24px -12px hsl(var(--shadow) / .25)',
      },
      keyframes: {
        'fade-in': { from: { opacity: '0', transform: 'translateY(4px)' }, to: { opacity: '1', transform: 'none' } },
        'slide-in': { from: { opacity: '0', transform: 'translateX(-6px)' }, to: { opacity: '1', transform: 'none' } },
      },
      animation: { 'fade-in': 'fade-in .18s ease-out both', 'slide-in': 'slide-in .18s ease-out both' },
    },
  },
  plugins: [],
}
