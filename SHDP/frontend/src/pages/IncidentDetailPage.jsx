import { useParams } from 'react-router-dom'
import IncidentDetail from '../components/IncidentDetail'

export default function IncidentDetailPage() {
  const { id } = useParams()
  return (
    <div className="h-full">
      <IncidentDetail id={id} />
    </div>
  )
}
