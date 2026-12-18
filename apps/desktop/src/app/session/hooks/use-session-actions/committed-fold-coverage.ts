/**
 * Whether committed history already carries a live assistant bubble: the
 * durable-identity checks `preserveLocalPendingTurnMessages` runs before it
 * keeps a live bubble the refreshed page has no id for.
 */

import { textWithoutReferenceLines } from '@/components/assistant-ui/reference-kinds'
import { type ChatMessage, chatMessageText } from '@/lib/chat-messages'

import { isStrictAnswerTextExtension, lastFoldedResponseText } from './committed-reply'
import { isLiveTailRow, isPromptMessage as isPrompt } from './optimistic-user-dedup'
import { conflictingTranscriptIdentity, transcriptRowIds } from './pending-turn-identity'

export const toolCallIdsOf = (message: ChatMessage) =>
  message.parts.flatMap(part => (part.type === 'tool-call' ? [part.toolCallId] : []))

const textPartsOf = (message: ChatMessage) =>
  message.parts.flatMap(part => {
    const text = part.type === 'text' ? textWithoutReferenceLines(part.text).trim() : ''

    return text ? [text] : []
  })

/**
 * Committed rows folding the local turn around `index`, for ANY turn, not just
 * the latest: rows sharing a tool call id with that turn, plus the assistant
 * rows after its prompt's durable twin. Only the latest turn may fall back to
 * position (everything after the last stored prompt).
 */
function committedFoldsOfLocalTurn(candidates: ChatMessage[], previous: ChatMessage[], index: number): ChatMessage[] {
  const start = previous.findLastIndex((row, at) => at < index && isPrompt(row))
  const end = previous.findIndex((row, at) => at > index && isPrompt(row))

  const turnToolIds = new Set(
    previous
      .slice(start + 1, end < 0 ? undefined : end)
      .flatMap(toolCallIdsOf)
      .filter(Boolean)
  )

  const owner = previous[start]
  const ownerRowIds = owner ? transcriptRowIds(owner) : []

  const anchor = owner
    ? candidates.findIndex(row => row.id === owner.id || transcriptRowIds(row).some(id => ownerRowIds.includes(id)))
    : -1

  const from = anchor >= 0 ? anchor : end < 0 ? candidates.findLastIndex(isPrompt) : candidates.length
  const until = candidates.findIndex((row, at) => at > from && isPrompt(row))
  const segment = new Set(candidates.slice(from + 1, until < 0 ? undefined : until))

  return candidates.filter(
    row =>
      row.role === 'assistant' &&
      !isLiveTailRow(row) &&
      (segment.has(row) || toolCallIdsOf(row).some(id => turnToolIds.has(id)))
  )
}

const hasWholeLines = (haystack: string, needle: string) => `\n${haystack}\n`.includes(`\n${needle}\n`)

/**
 * A fold carries sealed text verbatim as a text part, or inside Thinking when
 * the provider stored public commentary in `reasoning` (Codex Responses, #119716).
 */
const foldCarriesText = (fold: ChatMessage, text: string) =>
  fold.parts.some(part =>
    part.type === 'text'
      ? textWithoutReferenceLines(part.text).trim() === text
      : part.type === 'reasoning' && hasWholeLines(part.text, text)
  )

/**
 * History folds a tool-heavy turn into one bubble, while the live stream sealed
 * each interim segment and the final answer as bubbles of their own. A sealed
 * live bubble is that same occurrence when its turn's folds hold every tool
 * call it ran (durable identity) and its text, either verbatim (a sealed middle
 * segment, #119540) or as the final answer, equal or extended (#118670). This
 * holds with a partial or missing completion receipt, where full-bubble
 * equality sees neither.
 *
 * A still-streaming bubble with tool calls is that occurrence only through its
 * answer after the tools: a fold that committed that response (equal or
 * extended) proves the tools before it finished. A reconnect resume can land
 * the committed reply ahead of the turn's `message.complete`, and keeping the
 * live bubble then drew the answer twice until the next refresh.
 */
function durableFoldCoversLiveResponse(folds: ChatMessage[], live: ChatMessage): boolean {
  const liveToolIds = toolCallIdsOf(live)
  const sealed = live.pending !== true || live.interim === true

  if (!folds.length || liveToolIds.some(id => !id)) {
    return false
  }

  const liveTexts = textPartsOf(live)

  const answer = liveToolIds.length
    ? lastFoldedResponseText(live)
    : textWithoutReferenceLines(chatMessageText(live)).trim()

  if (!answer && !liveTexts.length && !liveToolIds.length) {
    return false
  }

  const foldedToolIds = new Set(folds.flatMap(toolCallIdsOf))

  if (!liveToolIds.every(id => foldedToolIds.has(id))) {
    return false
  }

  if (sealed && liveTexts.every(text => folds.some(fold => foldCarriesText(fold, text)))) {
    return true
  }

  return (
    Boolean(answer) &&
    folds.some(fold => {
      const folded = lastFoldedResponseText(fold)

      return folded === answer || isStrictAnswerTextExtension(folded, answer)
    })
  )
}

/**
 * A live bubble is already committed when its own turn's folds cover it.
 *
 * A SETTLED bubble with tool calls is also checked against every committed
 * reply on the page. It can sit after a newer turn's committed reply: a
 * background tab missed its turn's message.complete, and the next send settled
 * the leftover (finalizeInterruptedMessages) and appended its prompt after it.
 * The own-turn lookup then reads it as the NEWER turn's output and finds no
 * match. Its tool call ids are durable identity: a committed reply holding
 * every one of them and every text segment is that stored turn's copy.
 */
export function committedFoldsCoverLiveBubble(
  candidates: ChatMessage[],
  page: ChatMessage[],
  previous: ChatMessage[],
  index: number
): boolean {
  const live = previous[index]

  if (durableFoldCoversLiveResponse(committedFoldsOfLocalTurn(candidates, previous, index), live)) {
    return true
  }

  if (live.pending === true || toolCallIdsOf(live).length === 0) {
    return false
  }

  const committed = page.filter(
    row => row.role === 'assistant' && !isLiveTailRow(row) && !conflictingTranscriptIdentity(live, row)
  )

  return durableFoldCoversLiveResponse(committed, live)
}
