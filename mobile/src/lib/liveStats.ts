// The stream's live numbers, kept outside the main screen so the Tests screen can show them
// (the main screen shows no technical numbers since 0.8.0). A tiny store: set() replaces
// fields, subscribers are told; useLiveStats() reads it in a component.
import { useSyncExternalStore } from 'react'
import type { PublisherStats } from './publisher'

export interface LiveStats {
  stats: PublisherStats | null
  /** One line per finished minute of streaming (rate and size). */
  minutes: string[]
  /** The last question and when its answer was heard. */
  lastQuestion: string | null
  /** "Server … · picture … · quality …". */
  config: string
}

let current: LiveStats = { stats: null, minutes: [], lastQuestion: null, config: '' }
const listeners = new Set<() => void>()

export function getLiveStats(): LiveStats {
  return current
}

export function setLiveStats(patch: Partial<LiveStats>): void {
  current = { ...current, ...patch }
  for (const listener of listeners) listener()
}

export function subscribeLiveStats(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useLiveStats(): LiveStats {
  return useSyncExternalStore(subscribeLiveStats, getLiveStats, getLiveStats)
}
