import { expect, it } from 'vitest'
import { eventsUrl } from './events.ts'

it('uses wss on https pages and ws on http pages, same host', () => {
  expect(eventsUrl({ protocol: 'https:', host: 'localhost:5174' })).toBe('wss://localhost:5174/ws/events')
  expect(eventsUrl({ protocol: 'http:', host: '192.168.40.101:5174' })).toBe('ws://192.168.40.101:5174/ws/events')
})
