// @vitest-environment jsdom
// A server switch flipped on Connections before the profile's config arrives. The page paints
// last-known cards while `GET /api/config` is in flight, so a click there used to reach
// `writeEntry`, which needs the config to build the whole-map save, and was dropped without a word.
import { QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type * as HermesApi from '@/hermes'
import { queryClient } from '@/lib/query-client'

import { useMcpServers } from './use-mcp-servers'

const api = vi.hoisted(() => ({
  getHermesConfigRecord: vi.fn(),
  saveMcpServerEnabled: vi.fn(),
  saveMcpServers: vi.fn(),
  testMcpServer: vi.fn()
}))

vi.mock('@/hermes', async importOriginal => ({
  ...(await importOriginal<typeof HermesApi>()),
  ...api
}))
vi.mock('@/store/notifications', () => ({ notify: vi.fn(), notifyError: vi.fn() }))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(r => (resolve = r))

  return { promise, resolve }
}

function mount() {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )

  return renderHook(() => useMcpServers({ gateway: null, profile: 'default' }), { wrapper })
}

beforeEach(() => {
  api.testMcpServer.mockResolvedValue({ ok: true, tools: [] })
  api.saveMcpServers.mockResolvedValue({ ok: true })
})

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.clearAllMocks()
})

describe('setServerEnabled before the config has loaded', () => {
  it('does not let the config read in flight undo the flip', async () => {
    const firstRead = deferred<object>()
    const saved = { linear: { enabled: false, url: 'https://x' }, notion: { url: 'https://y' } }
    api.getHermesConfigRecord.mockReturnValueOnce(firstRead.promise).mockResolvedValue({ mcp_servers: saved })
    api.saveMcpServerEnabled.mockResolvedValue({ enabled: false, name: 'linear', ok: true })

    const { result } = mount()
    expect(result.current.configLoading).toBe(true)

    await act(async () => {
      await result.current.setServerEnabled('linear', false)
    })
    expect(api.saveMcpServerEnabled).toHaveBeenCalledWith('linear', false, 'default')

    // The read that was in flight during the write answers with the value from before it.
    await act(async () => {
      firstRead.resolve({ mcp_servers: { linear: { url: 'https://x' }, notion: { url: 'https://y' } } })
    })

    await waitFor(() => expect(result.current.servers.linear?.enabled).toBe(false))

    // The next whole-map save from this page must not write the old value back.
    await act(async () => {
      await result.current.setServerEnabled('notion', false)
    })
    expect(api.saveMcpServers).toHaveBeenCalledTimes(1)
    expect(api.saveMcpServers.mock.calls[0][0].linear.enabled).toBe(false)
  })

  it('shows the flip at once and until the config confirms it', async () => {
    const reRead = deferred<object>()
    api.getHermesConfigRecord.mockReturnValueOnce(new Promise(() => undefined)).mockReturnValue(reRead.promise)
    api.saveMcpServerEnabled.mockResolvedValue({ enabled: false, name: 'linear', ok: true })

    const { result } = mount()

    let save!: Promise<void>
    act(() => {
      save = result.current.setServerEnabled('linear', false)
    })
    expect(result.current.pendingEnabled).toEqual({ linear: false })
    await act(() => save)
    expect(result.current.pendingEnabled).toEqual({ linear: false })

    await act(async () => {
      reRead.resolve({ mcp_servers: { linear: { enabled: false, url: 'https://x' } } })
    })
    await waitFor(() => expect(result.current.pendingEnabled).toEqual({}))
  })

  it('drops the shown flip when the save fails', async () => {
    api.getHermesConfigRecord.mockReturnValue(new Promise(() => undefined))
    api.saveMcpServerEnabled.mockRejectedValue(new Error('denied'))

    const { result } = mount()

    await act(async () => {
      await result.current.setServerEnabled('linear', false)
    })

    expect(result.current.pendingEnabled).toEqual({})
  })
})
