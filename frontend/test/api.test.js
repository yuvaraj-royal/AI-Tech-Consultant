import assert from 'node:assert/strict'
import { test } from 'node:test'
import { groupSources, inbox, knowledge, request, safeUrl, scope } from '../src/api.js'

function capture(t, response = { status: 'ok' }, options) {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json(response, options))
  return index => {
    const [url, config] = fetch.mock.calls[index].arguments
    return { url, method: config.method, body: config.body ? JSON.parse(config.body) : undefined }
  }
}

test('knowledge submits the actual Task 1 question contract and preserves retrieval-only responses', async t => {
  const result = { mode: 'retrieval_only', answer: null, citations: [], status: 'retrieved', escalation: null }
  const call = capture(t, result)
  assert.deepEqual(await knowledge.ask('How do I import categories?'), result)
  assert.deepEqual(call(0), { url: '/api/knowledge/query', method: 'POST', body: { question: 'How do I import categories?' } })
  await knowledge.ingestion()
  assert.equal(call(1).url, '/api/knowledge/ingestion/status')
})

test('inbox review uses the selected draft version and sends body only for an edit', async t => {
  const call = capture(t)
  await inbox.review(11, 2, 'edit', 'Changed reply', 'Corrected scope')
  await inbox.review(11, 3, 'approve', null, 'Reviewed')
  await inbox.review(11, 3, 'reject')
  await inbox.send(11, 3)
  await inbox.stats()
  assert.deepEqual(call(0), {
    url: '/api/inbox/inbox/11/review', method: 'POST',
    body: { version: 2, action: 'edit', body: 'Changed reply', feedback: 'Corrected scope' },
  })
  assert.deepEqual(call(1).body, { version: 3, action: 'approve', feedback: 'Reviewed' })
  assert.deepEqual(call(2).body, { version: 3, action: 'reject' })
  assert.deepEqual(call(3), { url: '/api/inbox/inbox/11/simulate-send', method: 'POST', body: { version: 3 } })
  assert.equal(call(4).url, '/api/inbox/categories/stats')
})

test('escalation status looks up the backend record by ID', async t => {
  const call = capture(t, [{ id: 8, status: 'open' }, { id: 7, status: 'resolved', resolution: 'Reviewed' }])
  assert.equal((await knowledge.escalation(undefined, 7)).status, 'resolved')
  assert.match(call(0).url, /\/api\/knowledge\/escalations\?limit=100/)
})

test('scope keeps transcript lines intact and sends follow-up and review payloads to separate endpoints', async t => {
  const call = capture(t)
  const transcript = '  Kickoff\n[REQ category must] Import categories.'
  await scope.create('Directory', transcript)
  await scope.generate(2)
  await scope.review(2, 1, 'approve')
  await scope.compare(2, 'Follow-up')
  assert.deepEqual(call(0).body, { name: 'Directory', transcript })
  assert.deepEqual(call(1), { url: '/api/scope/projects/2/versions', method: 'POST', body: undefined })
  assert.deepEqual(call(2), { url: '/api/scope/projects/2/versions/1/review', method: 'POST', body: { action: 'approve' } })
  assert.deepEqual(call(3), { url: '/api/scope/projects/2/comparisons', method: 'POST', body: { transcript: 'Follow-up' } })
})

test('API failures render structured messages and retry information', async t => {
  capture(t, { detail: { code: 'knowledge_rate_limited' } }, { status: 429, headers: { 'Retry-After': '30' } })
  await assert.rejects(() => inbox.draft(2), /Knowledge Brain is rate limited.*30/)
})

test('citation and image links require HTTP(S) and reject embedded credentials', () => {
  assert.equal(safeUrl('https://example.org/article'), 'https://example.org/article')
  assert.equal(safeUrl('javascript:alert(1)'), null)
  assert.equal(safeUrl('https://user:secret@example.org/article'), null)
  assert.equal(safeUrl('/relative'), null)
})

test('proxy failures without valid JSON have a readable error', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('Bad gateway', { status: 502 }))
  await assert.rejects(() => request('scope', '/health'), /Meeting to Scope returned HTTP 502/)
})

test('one article keeps distinct cited passages and unrelated URLs stay separate', () => {
  const sources = ['a#intro', 'b', 'a#steps'].map((path, i) => ({
    id: i + 1, source_url: 'https://example.org/' + path, title: 'Guide', text: 'Step ' + i,
  }))
  const groups = groupSources(sources)
  assert.equal(groups.length, 2)
  assert.deepEqual(groups[0].passages, [sources[0], sources[2]])
})
