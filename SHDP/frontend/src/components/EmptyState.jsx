export default function EmptyState() {
  return (
    <div className="flex flex-col items-center justify-center h-full gap-5 bg-gray-950 select-none">
      {/* Waveform */}
      <div className="opacity-20">
        <svg width="140" height="44" viewBox="0 0 140 44" fill="none">
          <polyline
            points="0,22 12,10 24,34 36,4 48,38 60,10 72,26 84,8 96,36 108,14 120,30 132,12 140,22"
            stroke="#3b82f6"
            strokeWidth="2.5"
            fill="none"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </div>
      <div className="text-center">
        <p className="text-gray-400 text-sm font-medium">Select an incident</p>
        <p className="text-gray-600 text-xs mt-1">Choose a pipeline failure from the list to inspect</p>
      </div>
    </div>
  )
}
