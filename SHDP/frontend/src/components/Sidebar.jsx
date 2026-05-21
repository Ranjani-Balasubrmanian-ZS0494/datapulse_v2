import { useState, useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import useWebSocket from '../hooks/useWebSocket'
import { getNotifications, markRead } from '../api'

function PulseLogo() {
  return (
    <div className="w-9 h-9 bg-blue-600 rounded-xl flex items-center justify-center shadow-lg shadow-blue-900/40">
      <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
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

function BellIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round">
      <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.73 21a2 2 0 0 1-3.46 0" />
    </svg>
  )
}

function timeAgo(ts) {
  const diff = Math.floor((Date.now() - new Date(ts)) / 1000)
  if (diff < 60)    return `${diff}s ago`
  if (diff < 3600)  return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return `${Math.floor(diff / 86400)}d ago`
}

export default function Sidebar() {
  const navigate = useNavigate()
  const [notifs,  setNotifs]  = useState([])
  const [unread,  setUnread]  = useState(0)
  const [open,    setOpen]    = useState(false)
  const popupRef = useRef(null)

  // Initial load
  useEffect(() => {
    getNotifications()
      .then(data => {
        setNotifs(data || [])
        setUnread((data || []).filter(n => !n.is_read).length)
      })
      .catch(() => {})
  }, [])

  // Real-time updates
  const { lastMessage } = useWebSocket('/ws/notifications')
  useEffect(() => {
    if (!lastMessage) return
    if (lastMessage.type === 'notification') {
      setUnread(lastMessage.unread_count ?? 0)
      getNotifications().then(data => setNotifs(data || [])).catch(() => {})
    }
  }, [lastMessage])

  // Click-outside to close popup
  useEffect(() => {
    const handler = (e) => {
      if (popupRef.current && !popupRef.current.contains(e.target)) setOpen(false)
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [])

  const handleMarkRead = async (id) => {
    try {
      await markRead(id)
      setNotifs(prev => prev.map(n => n.id === id ? { ...n, is_read: true } : n))
      setUnread(u => Math.max(0, u - 1))
    } catch (_) {}
  }

  return (
    <div className="w-14 shrink-0 h-full bg-gray-900 border-r border-gray-800 flex flex-col items-center py-3 z-20">
      {/* Logo */}
      <button onClick={() => navigate('/')} className="mb-2" title="DataPulse">
        <PulseLogo />
      </button>

      {/* Spacer */}
      <div className="flex-1" />

      {/* Notification bell */}
      <div className="relative" ref={popupRef}>
        <button
          onClick={() => setOpen(o => !o)}
          title="Notifications"
          className={`w-9 h-9 rounded-xl flex items-center justify-center transition relative
            ${open ? 'bg-gray-700 text-white' : 'text-gray-500 hover:bg-gray-800 hover:text-gray-300'}`}
        >
          <BellIcon />
          {unread > 0 && (
            <span className="absolute top-0.5 right-0.5 min-w-[15px] h-[15px] px-0.5 bg-red-500
              rounded-full text-white text-[9px] font-bold flex items-center justify-center leading-none">
              {unread > 9 ? '9+' : unread}
            </span>
          )}
        </button>

        {open && (
          <div className="absolute bottom-11 left-12 w-72 bg-gray-800 border border-gray-700
            rounded-xl shadow-2xl overflow-hidden z-50 fade-in">
            <div className="px-3 py-2.5 border-b border-gray-700 flex items-center justify-between">
              <span className="text-xs font-semibold text-gray-200">Notifications</span>
              {unread > 0 && (
                <span className="text-xs text-blue-400 font-medium">{unread} unread</span>
              )}
            </div>
            <div className="max-h-80 overflow-y-auto scrollbar-thin">
              {notifs.length === 0 ? (
                <p className="text-gray-500 text-xs text-center py-6">No notifications yet</p>
              ) : (
                notifs.slice(0, 20).map(n => (
                  <div
                    key={n.id}
                    className={`px-3 py-2.5 border-b border-gray-700/50 cursor-pointer transition
                      hover:bg-gray-700/50 ${!n.is_read ? 'bg-gray-700/30' : ''}`}
                    onClick={() => { if (!n.is_read) handleMarkRead(n.id) }}
                  >
                    <div className="flex items-start gap-2">
                      {!n.is_read && (
                        <span className="w-1.5 h-1.5 rounded-full bg-blue-400 shrink-0 mt-1.5" />
                      )}
                      <div className="flex-1 min-w-0">
                        <p className="text-xs text-gray-300 leading-relaxed">{n.message}</p>
                        <p className="text-xs text-gray-600 mt-0.5">{timeAgo(n.created_at)}</p>
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
