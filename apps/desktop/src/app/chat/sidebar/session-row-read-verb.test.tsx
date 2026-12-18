// The row menu's read verb and its toggle follow the dot, not the rendered row.
// Project views render rows built from `projects.tree`, which never carries
// `unread`, while the dot paints from the loaded session slices. A verb read off
// the rendered row said "Mark as unread" on a lit row forever, and the toggle
// wrote `unread: true` to a session that was already unread.
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { $apiRequestScope } from '@/api/client'
import { StableNavigateProvider } from '@/app/stable-navigate'
import { RootTooltipProvider } from '@/components/ui/tooltip'
import type { SessionInfo } from '@/hermes'
import { setInterfaceMode } from '@/store/interface-mode'
import { $activeGatewayProfile } from '@/store/profile'
import { $sessions } from '@/store/session'
import { $unreadWriteGuard } from '@/store/session-unread-remote'
import { makeCwdSession } from '@/test/session-info'

import { SimplifiedSessionList } from './simplified-session-list'

const noop = () => {}

function mountProjectRow(listed: SessionInfo) {
  // What a project view renders: the same chat, minus the read state.
  const { unread: _dropped, ...projectRow } = listed
  const onUpdate = vi.fn()

  const { container } = render(
    <MemoryRouter>
      <StableNavigateProvider>
        <RootTooltipProvider>
          <SimplifiedSessionList
            activeSessionId={null}
            ambiguousIds={new Set()}
            onArchiveSession={noop}
            onBranchSession={noop}
            onDeleteSession={noop}
            onResumeSession={noop}
            onUpdate={onUpdate}
            pinnedIds={new Set()}
            sessions={[projectRow as SessionInfo]}
          />
        </RootTooltipProvider>
      </StableNavigateProvider>
    </MemoryRouter>
  )

  fireEvent.keyDown(container.querySelector<HTMLElement>('.portal-row-action')!, { key: 'Enter' })

  return onUpdate
}

const chat = (unread: boolean) =>
  makeCwdSession('/www/app', { connection_id: 'local', id: 'proj-chat', profile: 'default', title: 'Project chat', unread })

beforeEach(() => {
  setInterfaceMode('simple')
  $apiRequestScope.set({ connectionId: 'local', profile: 'default' })
  $activeGatewayProfile.set('default')
  $unreadWriteGuard.set(new Map())
})

afterEach(() => {
  cleanup()
  $sessions.set([])
  $unreadWriteGuard.set(new Map())
  $apiRequestScope.set({ connectionId: null, profile: null })
})

describe('a project row whose chat is unread in the session list', () => {
  it('offers Mark as read, and marking it read writes unread: false', () => {
    const listed = chat(true)
    $sessions.set([listed])

    const onUpdate = mountProjectRow(listed)

    expect(screen.queryByRole('menuitem', { name: /Mark as unread/ })).toBeNull()
    fireEvent.click(screen.getByRole('menuitem', { name: /Mark as read/ }))

    expect(onUpdate).toHaveBeenCalledWith(expect.objectContaining({ id: 'proj-chat' }), 'unread', false)
  })
})
