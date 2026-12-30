// @vitest-environment node
import { describe, expect, it, vi } from 'vitest'
import { displayAnswer, displayStream } from '../chatApi'

vi.mock('../supabase', () => ({ authedFetch: vi.fn() }))

function splitResponse(text: string) {
  return new Response(new ReadableStream<Uint8Array>({
    start(controller) {
      for (const byte of new TextEncoder().encode(text)) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    },
  }))
}

describe('assistant answer rendering', () => {
  const status = '<thinkitem ephemeral="true">Checking</thinkitem>'

  it('preserves structured responses and status items across chunk boundaries', async () => {
    const native = '<content thesys="true">{"component":{"component":"Card"}}</content>'
    expect(displayAnswer(native)).toBe(native)
    const response = displayStream(splitResponse(status + native))
    expect(await response.text()).toBe(status + native)
  })

  it('renders stored and streamed plain text with the same safe component', async () => {
    const text = '€20 < €30 & "cash"'
    const stored = displayAnswer(text)
    expect(stored).toContain('"component":"TextContent"')
    expect(stored).toContain('€20 &lt; €30 &amp;')
    expect(await displayStream(splitResponse(status + text)).text()).toBe(status + stored)
  })

  it('leaves failed responses for normal error handling', () => {
    const res = new Response('Unavailable', { status: 503 })
    expect(displayStream(res)).toBe(res)
  })
})
