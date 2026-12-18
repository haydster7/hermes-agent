import { JsonRpcGatewayError } from '@hermes/shared'
import { describe, expect, it, vi } from 'vitest'

import { type GatewayRequest, resumeStoredRuntimeSession, withSessionNotFoundResume } from './utils'

const notFound = () => new JsonRpcGatewayError('not_found', { code: 4001, data: { reason: 'not_found' } })

// On a gateway serving several profiles, a session.resume asked of a profile that does not hold the
// chat answers `not_found`. The profile recovery resolves comes from cached rows and can be wrong.
describe('stale-session recovery with a wrong profile guess', () => {
  it('asks once more without the guessed profile when that profile answers not_found', async () => {
    const calls: Array<Record<string, unknown>> = []

    const requestGateway = vi.fn(async (_method: string, params?: Record<string, unknown>) => {
      calls.push({ ...params })

      if (params?.profile === 'default') {
        throw notFound()
      }

      return { session_id: 'rt-fresh' }
    }) as unknown as GatewayRequest

    const id = await resumeStoredRuntimeSession('stored-guess-1', {
      requestGateway,
      resolveProfile: async () => 'default'
    })

    expect(id).toBe('rt-fresh')
    expect(calls.map(params => params.profile)).toEqual(['default', undefined])
  })

  it('surfaces any other refusal without a second resume', async () => {
    const requestGateway = vi.fn(async () => {
      throw new JsonRpcGatewayError('permission_denied', { code: 4001, data: { reason: 'permission_denied' } })
    }) as unknown as GatewayRequest

    await expect(
      resumeStoredRuntimeSession('stored-guess-2', { requestGateway, resolveProfile: async () => 'work' })
    ).rejects.toThrow('permission_denied')
    expect(requestGateway).toHaveBeenCalledTimes(1)
  })

  it('a send into an older chat recovers instead of surfacing not_found', async () => {
    let submits = 0

    const requestGateway = vi.fn(async (_method: string, params?: Record<string, unknown>) =>
      params?.profile === 'default' ? Promise.reject(notFound()) : { session_id: 'rt-fresh' }
    ) as unknown as GatewayRequest

    const call = vi.fn(async (sid: string) => {
      submits += 1

      if (submits === 1) {
        throw notFound()
      }

      return `sent:${sid}`
    })

    const outcome = await withSessionNotFoundResume('rt-dead', 'stored-guess-3', call, {
      requestGateway,
      resolveProfile: async () => 'default'
    })

    expect(outcome).toEqual({ recovered: true, result: 'sent:rt-fresh', sessionId: 'rt-fresh' })
  })
})
