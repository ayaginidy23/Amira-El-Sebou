// Layout and pages. Not logged in -> login screen. Each page checks the user's role
// and sits inside an ErrorBoundary, so one broken page never blanks the whole app.
// The assistant chat lives above the pages (ChatProvider), so it survives page changes.
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useAuth } from './auth'
import { ChatProvider } from './chat'
import ErrorBoundary from './components/ErrorBoundary'
import Header from './components/Header'
import { Card } from './components/ui'
import Admin from './pages/Admin'
import Assistant from './pages/Assistant'
import Customer360 from './pages/Customer360'
import Customers from './pages/Customers'
import Forecast from './pages/Forecast'
import Login from './pages/Login'
import Overview from './pages/Overview'
import Pricing from './pages/Pricing'
import Treasury from './pages/Treasury'
import { useSettings } from './settings'

function Guard({ role, children }) {
  const { can } = useAuth()
  const { t } = useSettings()
  if (can(role)) return children
  return (
    <div className="page">
      <Card><p className="muted">{t('common.noAccess', { role: t(`roles.${role}`) })}</p></Card>
    </div>
  )
}

export default function App() {
  const location = useLocation()
  const { user } = useAuth()
  if (!user) return <Login />

  return (
    <ChatProvider key={user.username}>
      <Header />
      <main>
        <ErrorBoundary resetKey={location.pathname}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/pricing" element={<Pricing />} />
            <Route path="/customers" element={<Guard role="manager"><Customers /></Guard>} />
            <Route path="/customers/:key" element={<Guard role="manager"><Customer360 /></Guard>} />
            <Route path="/treasury" element={<Treasury />} />
            <Route path="/forecast" element={<Forecast />} />
            <Route path="/assistant" element={<Guard role="manager"><Assistant /></Guard>} />
            <Route path="/admin" element={<Guard role="admin"><Admin /></Guard>} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </ErrorBoundary>
      </main>
    </ChatProvider>
  )
}
