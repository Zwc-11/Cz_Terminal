import { useState, useEffect } from 'react'

export default function useWebSocket(url) {
    const [data, setData] = useState(null)
    const [connected, setConnected] = useState(false)

    useEffect(() => {
        if (!url) {
            setConnected(false)
            setData(null)
            return undefined
        }

        let ws = null
        let reconnectTimeout = null

        const connect = () => {
            try {
                ws = new WebSocket(url)

                ws.onopen = () => {
                    console.log('WebSocket connected')
                    setConnected(true)
                }

                ws.onmessage = (event) => {
                    try {
                        const parsed = JSON.parse(event.data)
                        setData(parsed)
                    } catch (e) {
                        console.error('Failed to parse message:', e)
                    }
                }

                ws.onerror = (error) => {
                    console.error('WebSocket error:', error)
                }

                ws.onclose = () => {
                    console.log('WebSocket disconnected')
                    setConnected(false)
                    // Reconnect after 2 seconds
                    reconnectTimeout = setTimeout(connect, 2000)
                }
            } catch (error) {
                console.error('Connection error:', error)
                reconnectTimeout = setTimeout(connect, 2000)
            }
        }

        connect()

        return () => {
            if (ws) {
                ws.close()
            }
            if (reconnectTimeout) {
                clearTimeout(reconnectTimeout)
            }
        }
    }, [url])

    return { data, connected }
}
