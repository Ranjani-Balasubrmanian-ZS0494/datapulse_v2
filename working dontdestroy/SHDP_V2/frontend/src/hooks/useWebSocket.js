/**
 * useWebSocket.js
 * ---------------
 * Custom hook for subscribing to real-time incident updates via WebSocket.
 *
 * Features:
 *   - Auto-connects when incidentId changes
 *   - Exponential back-off reconnect (capped at 10s)
 *   - onMessage callback fires for every incoming JSON message
 *   - Exposes connected state for UI indicators
 *
 * Usage:
 *   import { useWebSocket } from '../hooks/useWebSocket.js'
 *   useWebSocket(incident?.id, { onMessage: (msg) => console.log(msg) })
 */

import { useEffect, useRef, useState, useCallback } from 'react'

const BASE_WS_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8000')
  .replace(/^http/, 'ws')   // http → ws, https → wss

const MAX_BACKOFF_MS = 10_000

export function useWebSocket(incidentId, { onMessage, enabled = true } = {}) {
  const wsRef = useRef(null)
  const retryRef = useRef(null)
  const backoffRef = useRef(500)
  const [connected, setConnected] = useState(false)

  const onMessageRef = useRef(onMessage)
  onMessageRef.current = onMessage   // always call the latest callback

  const connect = useCallback(() => {
    if (!incidentId || !enabled) return
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) return

    const url = `${BASE_WS_URL}/ws/incidents/${incidentId}`
    const ws = new WebSocket(url)
    wsRef.current = ws

    ws.onopen = () => {
      setConnected(true)
      backoffRef.current = 500   // reset back-off on successful connect
    }

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        if (onMessageRef.current) onMessageRef.current(data)
      } catch (_) {}
    }

    ws.onclose = () => {
      setConnected(false)
      if (!enabled) return
      // Exponential back-off reconnect
      retryRef.current = setTimeout(() => {
        backoffRef.current = Math.min(backoffRef.current * 2, MAX_BACKOFF_MS)
        connect()
      }, backoffRef.current)
    }

    ws.onerror = () => {
      ws.close()   // triggers onclose → reconnect
    }
  }, [incidentId, enabled])

  useEffect(() => {
    connect()
    return () => {
      clearTimeout(retryRef.current)
      if (wsRef.current) {
        wsRef.current.onclose = null   // prevent reconnect on intentional close
        wsRef.current.close()
        wsRef.current = null
      }
      setConnected(false)
      backoffRef.current = 500
    }
  }, [connect])

  return { connected }
}
