import NotificationBell from './NotificationBell'

function PulseLogo() {
  return (
    <div className="w-8 h-8 bg-blue-600 rounded-lg flex items-center justify-center shadow-sm shrink-0">
      <svg width="16" height="16" viewBox="0 0 18 18" fill="none">
        <polyline
          points="1,9 4,4 7,14 10,2 13,13 16,7 18,9"
          stroke="white"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </div>
  )
}

export default function TopBar() {
  return (
    <div className="sticky top-0 z-40 bg-white border-b border-slate-200 shrink-0">
      <div className="max-w-6xl mx-auto px-6 py-4 flex items-center gap-3">
        <PulseLogo />
        <span className="text-base font-bold text-slate-900 tracking-tight">DataPulse</span>
        <div className="ml-auto">
          <NotificationBell />
        </div>
      </div>
    </div>
  )
}
