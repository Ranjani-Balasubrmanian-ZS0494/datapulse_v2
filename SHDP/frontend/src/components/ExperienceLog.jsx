import { useState, useEffect } from 'react'

const OUTCOME_COLORS = {
  succeeded: 'text-green-400',
  failed:    'text-red-400',
  rejected:  'text-orange-400',
  unknown:   'text-gray-400',
}

export default function ExperienceLog({ pipelineName }) {
  const [experiences, setExperiences] = useState([])

  useEffect(() => {
    if (!pipelineName) return
    fetch(`http://localhost:8000/analytics/summary`)
      .catch(() => {})

    // Fetch experiences by searching analytics data
    // (Full experience search would need a dedicated endpoint; we show from analytics for now)
  }, [pipelineName])

  if (experiences.length === 0) return null

  return (
    <div className="bg-gray-800 border border-gray-700 rounded-lg p-4 space-y-3">
      <h2 className="font-semibold text-white text-sm">Past Experiences — Similar Incidents</h2>
      <p className="text-gray-400 text-xs">What we learned from previous failures on this pipeline.</p>
      <div className="space-y-2">
        {experiences.map((exp, i) => (
          <div key={i} className="bg-gray-900 rounded p-3 text-xs space-y-1">
            <div className="flex gap-2">
              <span className={`font-semibold ${OUTCOME_COLORS[exp.outcome] || 'text-gray-400'}`}>
                {exp.outcome?.toUpperCase()}
              </span>
              <span className="text-gray-500">·</span>
              <span className="font-mono text-blue-300">{exp.final_proposal}</span>
              <span className="text-gray-500">·</span>
              <span className="text-gray-400">confidence {Math.round((exp.final_confidence || 0) * 100)}%</span>
            </div>
            {exp.conversation_summary && (
              <p className="text-gray-300">{exp.conversation_summary}</p>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
