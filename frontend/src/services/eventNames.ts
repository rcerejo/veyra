import { useEffect, useState } from 'react'
import { api } from './api'

/** Event names stored in the connected data, most frequent first. */
export function useEventNames() {
  const [names, setNames] = useState<string[]>([])
  useEffect(() => { api.eventNames().then(result => setNames(result.events)).catch(() => setNames([])) }, [])
  return names
}
