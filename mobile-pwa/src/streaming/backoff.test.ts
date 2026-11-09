import { expect, it } from 'vitest'
import { backoffDelay } from './backoff.ts'

it('grows 1, 2, 4, 8 s then stays at 10 s', () => {
  expect([0, 1, 2, 3, 4, 10].map(backoffDelay)).toEqual([1000, 2000, 4000, 8000, 10000, 10000])
})
