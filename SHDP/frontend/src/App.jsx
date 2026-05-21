import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import LandingPage from './pages/LandingPage'
import IncidentDetailPage from './pages/IncidentDetailPage'

export default function App() {
  return (
    <BrowserRouter>
      <div className="h-full">
        <Routes>
          <Route path="/"              element={<LandingPage />} />
          <Route path="/incidents/:id" element={<IncidentDetailPage />} />
          <Route path="*"              element={<Navigate to="/" replace />} />
        </Routes>
      </div>
    </BrowserRouter>
  )
}
