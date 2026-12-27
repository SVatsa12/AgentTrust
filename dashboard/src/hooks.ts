import { useEffect, useState } from 'react'
import type { Api, Event, Snapshot } from './api'

export function useDashboard(client: Api | null, refresh: number) {
  const [data, setData] = useState<Snapshot | null>(null)
  const [events, setEvents] = useState<Event[]>([])
  const [cursor, setCursor] = useState(0)
  const [updated, setUpdated] = useState<number | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!client) return
    const abort = new AbortController()
    let next = cursor
    let timer: number
    const fetchOnce = async () => {
      try {
        const [snapshot, batch] = await Promise.all([client.snapshot(abort.signal), client.events(next, abort.signal)])
        if (abort.signal.aborted) return
        setData(snapshot)
        if (batch.length) {
          next = batch[batch.length - 1].id
          setCursor(next)
          setEvents(previous => [...previous, ...batch].slice(-600))
        }
        setUpdated(Date.now())
        setError('')
        timer = window.setTimeout(fetchOnce, batch.length === 200 ? 200 : 2200)
      } catch (problem) {
        if (abort.signal.aborted) return
        setError(problem instanceof Error ? problem.message : 'Connection unavailable.')
        timer = window.setTimeout(fetchOnce, 3500)
      }
    }
    void fetchOnce()
    return () => { abort.abort(); window.clearTimeout(timer) }
    // The cursor is captured per poll loop and preserved across manual refreshes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, refresh])
  return { data, events, updated, error }
}

export function useResource<T>(load: ((signal: AbortSignal) => Promise<T>) | null, interval = 2500) {
  const [value, setValue] = useState<T | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    setValue(null)
    setError('')
    if (!load) return
    const abort = new AbortController()
    let timer: number
    const poll = async () => {
      try {
        const response = await load(abort.signal)
        if (abort.signal.aborted) return
        setValue(response)
        setError('')
      } catch (problem) {
        if (abort.signal.aborted) return
        setError(problem instanceof Error ? problem.message : 'Could not load data.')
      }
      if (!abort.signal.aborted) timer = window.setTimeout(poll, interval)
    }
    void poll()
    return () => { abort.abort(); window.clearTimeout(timer) }
  }, [load, interval])
  return { value, error }
}
