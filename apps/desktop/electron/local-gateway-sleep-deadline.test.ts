import { EventEmitter } from 'node:events'

import { afterEach, expect, test, vi } from 'vitest'

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  vi.doUnmock('node:child_process')
  vi.resetModules()
})

const pendingChild = () =>
  Object.assign(new EventEmitter(), { stdout: new EventEmitter(), stderr: new EventEmitter(), kill: vi.fn(() => true) })

// Timers are faked and the wall clock is driven by hand. `asleep(ms)` is the machine asleep with this
// process frozen: on wake its overdue timers come due at once, having seen no time pass, and the wall
// clock has jumped.
const clock = () => {
  let now = 1_000_000
  vi.spyOn(Date, 'now').mockImplementation(() => now)
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })

  return {
    awake: async (ms: number) => {
      for (let i = 0; i < ms / 100; i++) {
        now += 100
        await vi.advanceTimersByTimeAsync(100)
      }
    },
    asleep: async (ms: number) => {
      await vi.advanceTimersByTimeAsync(ms)
      now += ms
      await vi.advanceTimersByTimeAsync(1_000)
      now += 1_000
    }
  }
}

const loadEnsure = async (child: ReturnType<typeof pendingChild>) => {
  vi.doMock('node:child_process', () => ({ spawn: () => child }))
  const { runGatewayEnsure } = await import('./local-gateway')

  return () =>
    runGatewayEnsure({ command: 'owned-client', args: [], env: {}, shell: false }, '.', 'profile', {}, { timeoutMs: 10_000 })
}

test('time the machine spends asleep is not charged to the ensure deadline', async () => {
  const child = pendingChild()
  const ensure = await loadEnsure(child)
  const time = clock()
  const run = ensure()

  await time.awake(3_000)
  await time.asleep(3_600_000)
  expect(child.kill).not.toHaveBeenCalled()

  child.emit('close', 0)
  await expect(run).resolves.toMatchObject({ code: 0 })
})

test('an ensure client awake past its deadline is still killed', async () => {
  const child = pendingChild()
  const ensure = await loadEnsure(child)
  const time = clock()
  const timedOut = expect(ensure()).rejects.toThrow('timed out')

  await time.awake(3_000)
  await time.asleep(3_600_000) // charged two seconds at most, never the hour
  await time.awake(4_000)
  expect(child.kill).not.toHaveBeenCalled()
  await time.awake(3_000)
  expect(child.kill.mock.calls[0]).toEqual([])
  await time.awake(1_000)
  await timedOut
})
