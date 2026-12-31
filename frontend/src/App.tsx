import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import { AuthProvider, useAuth } from '@/lib/auth'
import { ToastProvider, EmptyState, Button } from '@/components/ui'
import { Layout } from '@/components/Layout'
import { Login } from '@/pages/Login'
import { Library } from '@/pages/Library'
import { AppDetailPage } from '@/pages/AppDetail'
import { Logs } from '@/pages/Jobs'
import { Trash } from '@/pages/Trash'
import { Duplicates } from '@/pages/Duplicates'
import { Shares } from '@/pages/Shares'
import { Settings } from '@/pages/Settings'
import { PublicShare } from '@/pages/PublicShare'
import { Link } from 'react-router-dom'

function Splash() {
  return (
    <div className="grid min-h-screen place-items-center bg-bg">
      <div className="flex flex-col items-center gap-3">
        <Loader2 className="h-5 w-5 animate-spin text-muted" />
        <p className="text-[12px] text-muted">正在连接…</p>
      </div>
    </div>
  )
}

function Protected({ children }: { children: React.ReactNode }) {
  const { user, loading, setup } = useAuth()
  const location = useLocation()

  if (loading) return <Splash />
  if (!setup?.initialized || !user) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />
  }
  return <>{children}</>
}

function PublicOnly({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth()
  if (loading) return <Splash />
  if (user) return <Navigate to="/" replace />
  return <>{children}</>
}

function NotFound() {
  return (
    <div className="card">
      <EmptyState
        title="页面不存在"
        hint="地址可能已经变了。"
        action={
          <Link to="/">
            <Button variant="primary" size="sm">回到资源库</Button>
          </Link>
        }
      />
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ToastProvider>
          <Routes>
            <Route path="/share/:token" element={<PublicShare />} />
            <Route
              path="/login"
              element={
                <PublicOnly>
                  <Login />
                </PublicOnly>
              }
            />
            <Route
              element={
                <Protected>
                  <Layout />
                </Protected>
              }
            >
              <Route index element={<Library />} />
              <Route path="apps/:id" element={<AppDetailPage />} />
              <Route path="jobs" element={<Logs />} />
              <Route path="duplicates" element={<Duplicates />} />
              <Route path="trash" element={<Trash />} />
              <Route path="shares" element={<Shares />} />
              <Route path="settings" element={<Settings />} />
              <Route path="*" element={<NotFound />} />
            </Route>
          </Routes>
        </ToastProvider>
      </AuthProvider>
    </BrowserRouter>
  )
}