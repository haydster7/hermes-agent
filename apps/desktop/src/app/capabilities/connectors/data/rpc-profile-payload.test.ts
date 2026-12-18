import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  connectorCatalog,
  listConnectors,
  listMcpServers,
  mcpServerStatus,
  removeConnectorAccount,
  setMcpBearerToken
} from './rpc'

const requestGatewayForAgent = vi.hoisted(() => vi.fn(async (..._args: unknown[]): Promise<unknown> => ({})))

vi.mock('@/store/gateway', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  requestGatewayForAgent
}))

afterEach(() => requestGatewayForAgent.mockClear())

// Every method this wrapper sends is profile-scoped on the backend (`_profile_scoped_rpc`) and runs in
// the backend's launch profile when the payload has no `profile`. A socket shared by several profiles
// (a multiplexed remote gateway) does not add one, so the route alone cannot pick the profile.
describe('connector and MCP server calls name their profile in the payload', () => {
  const scope = { connectionId: 'remote-1', profile: 'research' }

  it.each<[string, () => Promise<unknown>]>([
    ['mcp.servers.list', () => listMcpServers(scope)],
    ['mcp.servers.status', () => mcpServerStatus(scope)],
    ['mcp.servers.set_api_key', () => setMcpBearerToken(scope, 'reports', 'secret')],
    ['connectors.list', () => listConnectors(scope)],
    ['connectors.catalog', () => connectorCatalog(scope)],
    ['connectors.accounts.remove', () => removeConnectorAccount(scope, 'ca_1')]
  ])('%s carries the scoped profile', async (method, run) => {
    await run()

    const [connectionId, profile, sent, params] = requestGatewayForAgent.mock.calls[0]
    expect([connectionId, profile, sent]).toEqual(['remote-1', 'research', method])
    expect(params).toMatchObject({ profile: 'research' })
  })

  it('leaves the payload unscoped when no profile is named', async () => {
    await listMcpServers({ connectionId: 'remote-1', profile: '' })

    expect(requestGatewayForAgent.mock.calls[0][3]).toEqual({})
  })
})
