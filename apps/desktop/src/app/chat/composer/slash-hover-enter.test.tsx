// @vitest-environment jsdom
// Hovering a `/` row lights it (`data-highlighted`), so Enter must take that
// row: the highlight is the only thing on screen that says what Enter will do.
// Driven through the real ChatBar key path with a fake gateway.
import { AssistantRuntimeProvider, useExternalStoreRuntime } from '@assistant-ui/react'
import type { ThreadMessageLike } from '@assistant-ui/react'
import { act, cleanup, fireEvent, render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { HermesGateway } from '@/hermes'
import { I18nProvider } from '@/i18n'
import { queryClient } from '@/lib/query-client'
import { mainComposerScope } from '@/store/composer'

import { composerPlainText, RICH_INPUT_SLOT } from './rich-editor'
import type { ChatBarState } from './types'

import { ChatBar } from './index'

const state: ChatBarState = {
  model: { canSwitch: false, model: '', provider: '' },
  tools: { enabled: false, label: '' },
  voice: { enabled: false, active: false }
}

const row = (text: string) => ({ display: text, kind: 'skill', meta: `${text} skill`, text })

// The backend ranks fuzzily: neither `/rev` row starts with `rev`.
const COMPLETIONS: Record<string, string[]> = {
  '/rev': ['/requesting-code-review', '/code-reviewer'],
  '/review': ['/compress', '/review', '/resume'],
  '/goal ship': ['/goal status', '/goal clear']
}

function fakeGateway(): HermesGateway {
  const request = vi.fn(async (method: string, params: Record<string, unknown> = {}) => {
    if (method === 'commands.catalog') {
      // `/goal` takes free text after its name (with a few subcommands offered).
      return { categories: [], commands: { '/goal': { argument_mode: 'mixed' } }, pairs: [['/goal', 'Set a goal']] }
    }

    if (method === 'complete.slash') {
      return { items: (COMPLETIONS[String(params.text)] ?? []).map(row) }
    }

    return {}
  })

  return { request } as unknown as HermesGateway
}

function Harness({ onSubmit }: { onSubmit: (text: string) => Promise<boolean> }) {
  const runtime = useExternalStoreRuntime({
    convertMessage: (message: ThreadMessageLike) => message,
    isRunning: false,
    messages: [] as ThreadMessageLike[],
    onNew: async () => {}
  })

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <MemoryRouter>
        <I18nProvider configClient={null} initialLocale="en">
          <ChatBar
            busy={false}
            disabled={false}
            gateway={fakeGateway()}
            onCancel={vi.fn()}
            onSteer={vi.fn(async () => true)}
            onSubmit={onSubmit}
            state={state}
          />
        </I18nProvider>
      </MemoryRouter>
    </AssistantRuntimeProvider>
  )
}

const rows = (container: HTMLElement) => [...container.querySelectorAll<HTMLButtonElement>('[role="listbox"] button')]

async function typeAndOpen(text: string, expectFirst: string) {
  const onSubmit = vi.fn(async (_text: string) => true)
  const { container } = render(<Harness onSubmit={onSubmit} />)
  const editor = container.querySelector<HTMLElement>(`[data-slot="${RICH_INPUT_SLOT}"]`)!

  editor.tabIndex = 0

  await act(async () => {
    editor.focus()
    editor.textContent = text
    const range = window.document.createRange()
    range.selectNodeContents(editor)
    range.collapse(false)
    window.getSelection()?.removeAllRanges()
    window.getSelection()?.addRange(range)
    fireEvent.input(editor)
    fireEvent.keyUp(editor, { key: text.at(-1) })
  })

  // Wait for the rows answering THIS query, with loading finished.
  await vi.waitFor(
    () => {
      expect(rows(container)[0]?.textContent).toContain(expectFirst)
      expect(container.querySelector('[role="listbox"] [data-slot="completion-loading"]')).toBeNull()
    },
    { timeout: 10_000 }
  )

  return { container, editor, onSubmit }
}

async function hoverThenEnter(container: HTMLElement, editor: HTMLElement, index: number) {
  await act(async () => {
    fireEvent.mouseEnter(rows(container)[index]!)
  })
  expect(rows(container)[index]!.hasAttribute('data-highlighted')).toBe(true)

  await act(async () => {
    fireEvent.keyDown(editor, { key: 'Enter' })
    fireEvent.keyUp(editor, { key: 'Enter' })
  })
}

afterEach(() => {
  cleanup()
  queryClient.clear()
  mainComposerScope.clear()
})

describe('Enter after hovering a `/` row', () => {
  it('takes the hovered row instead of sending the half-typed text', async () => {
    const { container, editor, onSubmit } = await typeAndOpen('/rev', 'requesting-code-review')

    await hoverThenEnter(container, editor, 1)

    expect(onSubmit).not.toHaveBeenCalled()
    expect(composerPlainText(editor).trim()).toBe('/code-reviewer')
  })

  it('takes the hovered row, not a different row that matches the typed text', async () => {
    const { container, editor, onSubmit } = await typeAndOpen('/review', 'compress')

    await hoverThenEnter(container, editor, 2)

    expect(onSubmit).not.toHaveBeenCalled()
    expect(composerPlainText(editor).trim()).toBe('/resume')
  })

  it('still sends free-text arguments when the pointer rests on a row', async () => {
    const { container, editor, onSubmit } = await typeAndOpen('/goal ship', 'goal status')

    await hoverThenEnter(container, editor, 0)

    await vi.waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0][0].trim()).toBe('/goal ship')
  })
})
