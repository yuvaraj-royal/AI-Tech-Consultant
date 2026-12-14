export const services = {
  knowledge: 'Knowledge Brain',
  inbox: 'Inbox Agent',
  scope: 'Meeting to Scope',
}

const explanations = {
  workflow_conflict: 'This item changed or the action is unavailable in its current state. Refresh and try again.',
  review_conflict: 'Only the latest pending proposal can be reviewed. Refresh to see the current version.',
  knowledge_unavailable: 'The Inbox Agent could not reach Knowledge Brain.',
  knowledge_rate_limited: 'Knowledge Brain is rate limited.',
  retrieval_unavailable: 'Knowledge Brain retrieval is unavailable.',
  analysis_provider_unavailable: 'The transcript analysis provider is unavailable.',
  ingestion_already_running: 'A knowledge ingestion job is already running.',
}

export async function request(service, path, { method = 'GET', body, signal } = {}) {
  let response
  try {
    response = await fetch('/api/' + service + path, {
      method, signal,
      ...(body === undefined ? {} : {
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      }),
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Error('Unable to connect to ' + services[service] + '.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = data?.detail
    const retryAfter = response.headers.get('Retry-After')
    const message = detail?.message || explanations[detail?.code] ||
      (Array.isArray(detail) ? detail.map(item => item.msg).join(' ') : typeof detail === 'string' ? detail : null) ||
      services[service] + ' returned HTTP ' + response.status + '.'
    throw new Error(message + (retryAfter ? ' Retry after ' + retryAfter + '.' : ''))
  }
  if (data === null) throw new Error(services[service] + ' returned an unreadable response.')
  return data
}

const post = (service, path, body) => request(service, path, { method: 'POST', body })
export const knowledge = {
  ask: question => post('knowledge', '/query', { question }),
  ingestion: signal => request('knowledge', '/ingestion/status', { signal }),
  run: () => post('knowledge', '/ingestion/run'),
  escalation: async (signal, id) => {
    for (let offset = 0; ; offset += 100) {
      const records = await request('knowledge', '/escalations?limit=100&offset=' + offset, { signal })
      const record = records.find(item => item.id === id)
      if (record) return record
      if (records.length < 100 || records.at(-1).id < id) return { status: null }
    }
  },
}
export const inbox = {
  list: (signal, offset = 0) => request('inbox', '/inbox?limit=100&offset=' + offset, { signal }),
  get: (id, signal) => request('inbox', '/inbox/' + id, { signal }),
  stats: signal => request('inbox', '/categories/stats', { signal }),
  classify: id => post('inbox', '/inbox/' + id + '/classify'),
  draft: id => post('inbox', '/inbox/' + id + '/drafts'),
  review: (id, version, action, body, feedback) => post('inbox', '/inbox/' + id + '/review', {
    version, action, ...(action === 'edit' ? { body } : {}), ...(feedback ? { feedback } : {}),
  }),
  send: (id, version) => post('inbox', '/inbox/' + id + '/simulate-send', { version }),
}
export const scope = {
  list: signal => request('scope', '/projects?limit=50', { signal }),
  create: (name, transcript) => post('scope', '/projects', { name, transcript }),
  versions: (id, signal) => request('scope', '/projects/' + id + '/versions', { signal }),
  generate: id => post('scope', '/projects/' + id + '/versions'),
  review: (id, version, action, feedback) => post('scope', '/projects/' + id + '/versions/' + version + '/review', {
    action, ...(feedback ? { feedback } : {}),
  }),
  comparisons: (id, signal) => request('scope', '/projects/' + id + '/comparisons', { signal }),
  compare: (id, transcript) => post('scope', '/projects/' + id + '/comparisons', { transcript }),
}

export function safeUrl(value) {
  try {
    const url = new URL(value)
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
}

export function groupSources(sources = []) {
  const groups = new Map()
  for (const source of sources) {
    const url = safeUrl(source.source_url)
    const key = url ? url.split('#')[0] : 'source-' + source.id
    if (!groups.has(key)) groups.set(key, { key, title: source.title, url, passages: [] })
    groups.get(key).passages.push(source)
  }
  return [...groups.values()]
}
