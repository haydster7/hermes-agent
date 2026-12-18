import { describe, expect, it } from 'vitest'

import { graftRefreshedTailOntoBackfill } from '@/app/chat/transcript-backfill'
import { preserveLocalPendingTurnMessages } from '@/app/session/hooks/use-session-actions/utils'
import { type ChatMessage, chatMessageText, toChatMessages } from '@/lib/chat-messages'
import type { SessionMessage } from '@/types/hermes'

/**
 * A tool turn that ran while its tab was in the background. The tab never got
 * the turn's message.complete, so its stream bubble kept its live id and no
 * stored row id. Sending the next prompt settled that leftover bubble
 * (finalizeInterruptedMessages: pending -> false) and appended the prompt after
 * it, so once the next turn committed, the bubble sat AFTER a newer turn's
 * stored reply. The refresh must still draw the earlier answer once.
 */

const at = (id: number) => 1_000 + id

const call = (id: string) => ({ id, type: 'function', function: { name: 'terminal', arguments: '{"command":"ls"}' } })

const stored: SessionMessage[] = [
  { id: 1, role: 'user', content: 'are the logs clean?', timestamp: at(1) },
  {
    id: 2,
    role: 'assistant',
    content: 'Checking the logs.',
    timestamp: at(2),
    tool_calls: [call('call-a1'), call('call-a2')]
  },
  { id: 3, role: 'tool', content: 'ok', tool_call_id: 'call-a1', tool_name: 'terminal', timestamp: at(3) },
  { id: 4, role: 'tool', content: 'ok', tool_call_id: 'call-a2', tool_name: 'terminal', timestamp: at(4) },
  { id: 5, role: 'assistant', content: 'Yes, the logs are clean.', timestamp: at(5) },
  { id: 10, role: 'user', content: 'and the build?', timestamp: at(10) },
  { id: 11, role: 'assistant', content: 'Looking at the build.', timestamp: at(11), tool_calls: [call('call-b1')] },
  { id: 12, role: 'tool', content: 'ok', tool_call_id: 'call-b1', tool_name: 'terminal', timestamp: at(12) },
  { id: 13, role: 'assistant', content: 'The build is green.', timestamp: at(13) }
] as SessionMessage[]

const tool = (toolCallId: string) => ({
  type: 'tool-call' as const,
  toolCallId,
  toolName: 'terminal',
  args: { command: 'ls' } as never,
  argsText: '{"command":"ls"}',
  result: 'ok'
})

/** The first turn's stream bubble as the background tab left it, settled by the next send. */
const staleBubble = (parts: ChatMessage['parts']): ChatMessage => ({
  id: 'assistant-stream-1700000000000-7',
  role: 'assistant',
  pending: false,
  parts
})

const firstTurnBubble = staleBubble([
  { type: 'text', text: 'Checking the logs.' },
  tool('call-a1'),
  tool('call-a2'),
  { type: 'text', text: '\n\nYes, the logs are clean.' }
])

const refresh = (previous: ChatMessage[]) =>
  preserveLocalPendingTurnMessages(graftRefreshedTailOntoBackfill(toChatMessages(stored), previous), previous)

const count = (messages: ChatMessage[], text: string) =>
  messages.filter(message => message.role === 'assistant' && chatMessageText(message).includes(text)).length

describe('a background-tab reply settled by the next send', () => {
  it('draws the earlier answer once, with the newest reply last', () => {
    const merged = refresh([...toChatMessages(stored), firstTurnBubble])

    expect(count(merged, 'Yes, the logs are clean.')).toBe(1)
    expect(merged.some(message => message.id.startsWith('assistant-stream-'))).toBe(false)
    expect(chatMessageText(merged.at(-1)!)).toContain('The build is green.')
  })

  it('still keeps a settled reply the store does not have', () => {
    const unsent = staleBubble([
      { type: 'text', text: 'Checking again.' },
      tool('call-c1'),
      { type: 'text', text: 'Not stored yet.' }
    ])

    const merged = refresh([...toChatMessages(stored), unsent])

    expect(merged.at(-1)?.id).toBe(unsent.id)
  })
})
