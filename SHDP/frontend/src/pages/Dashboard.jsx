import { useParams } from 'react-router-dom'
import Sidebar from '../components/Sidebar'
import IncidentList from '../components/IncidentList'
import IncidentDetail from '../components/IncidentDetail'
import EmptyState from '../components/EmptyState'

export default function Dashboard() {
  const { id } = useParams()

  return (
    <div className="flex h-full overflow-hidden bg-gray-950">
      {/* Pane 1 — Sidebar (56px) */}
      <Sidebar />

      {/* Pane 2 — Incident list (288px) */}
      <IncidentList selectedId={id} />

      {/* Pane 3 — Detail or empty state (flex-1) */}
      <div className="flex-1 min-w-0 h-full overflow-hidden">
        {id ? <IncidentDetail id={id} /> : <EmptyState />}
      </div>
    </div>
  )
}
