export default function Stepper({ stages, selected, onSelect }) {
  return (
    <nav className="flex items-start" aria-label="Incident progress">
      {stages.map((stage, i) => {
        const isLast      = i === stages.length - 1
        const isClickable = stage.complete || stage.active
        const isSelected  = selected === i
        const nextStage   = stages[i + 1]
        const connectorCls = !isLast
          ? (stage.complete && nextStage?.complete ? 'bg-blue-600'
            : stage.complete && nextStage?.active  ? 'bg-blue-300'
                                                   : 'bg-slate-200')
          : ''

        return (
          <div key={i} className={`flex items-start ${isLast ? '' : 'flex-1'}`}>
            {/* Stage node */}
            <button
              type="button"
              onClick={() => isClickable && onSelect(i)}
              className="flex flex-col items-center"
              style={{ minWidth: 72, cursor: isClickable ? 'pointer' : 'default' }}
            >
              {/* Pin caret slot */}
              <div className="h-5 flex items-end justify-center pb-0.5">
                {stage.active && (
                  <span className="text-blue-600 text-xl leading-none select-none">▼</span>
                )}
              </div>

              {/* Circle */}
              <div className={[
                'rounded-full flex items-center justify-center font-semibold select-none transition-all duration-200',
                stage.complete
                  ? 'w-10 h-10 bg-blue-600 text-white text-sm'
                  : stage.active
                    ? 'w-12 h-12 bg-white border-2 border-blue-600 text-blue-700 text-base ring-4 ring-blue-200 animate-pulse'
                    : 'w-10 h-10 bg-white border-2 border-slate-300 text-slate-400 text-sm',
              ].join(' ')}>
                {stage.complete ? '✓' : i + 1}
              </div>

              {/* Label */}
              <div className="mt-1.5">
                <span className={[
                  'whitespace-nowrap text-sm transition-colors',
                  stage.active
                    ? 'font-semibold text-blue-700'
                    : isSelected
                      ? 'font-medium text-blue-600'
                      : stage.complete
                        ? 'font-medium text-slate-700'
                        : 'font-medium text-slate-400',
                ].join(' ')}>
                  {stage.label}
                </span>
              </div>
            </button>

            {/* Connector */}
            {!isLast && (
              <div className={`flex-1 h-0.5 mx-2 mt-[40px] self-start transition-colors ${connectorCls}`} />
            )}
          </div>
        )
      })}
    </nav>
  )
}
