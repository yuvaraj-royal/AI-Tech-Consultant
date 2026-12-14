import { useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import {
  ArrowRight, ArrowUp, BookOpen, CalendarClock, Database, FileText, ImageOff,
  Layers3, Plus, RefreshCw, ShieldAlert, Sparkles, Workflow,
} from 'lucide-react'
import { groupSources, knowledge, safeUrl } from './api'
import { Badge, dateLabel, ErrorNotice, label, Link, Loader, useRemote } from './ui'

const suggestions = [
  { icon: Layers3, title: 'Import categories', question: 'How do I import categories from a CSV file?' },
  { icon: Workflow, title: 'Configure membership', question: 'How do I set up a paid membership plan?' },
  { icon: BookOpen, title: 'Set up a custom domain', question: 'How do I connect a custom domain to my directory?' },
]

function Screenshot({ url, title }) {
  const [failed, setFailed] = useState(false)
  return <a className="screenshot" href={url} target="_blank" rel="noreferrer">
    {failed ? <span><ImageOff size={18} /> Open screenshot separately</span> :
      <img src={url} alt={'Screenshot from ' + title} referrerPolicy="no-referrer" loading="lazy"
        onError={() => setFailed(true)} />}
  </a>
}

function ChatResult({ result }) {
  const citations = result.citations || []
  const images = new Map()
  for (const source of citations) {
    for (const candidate of [source.image_url, ...(source.images || [])]) {
      const url = safeUrl(candidate)
      if (url && !images.has(url)) images.set(url, source.title)
    }
  }
  return <div className="result">
    <div className="answer-heading"><strong>Knowledge Brain</strong><Badge value={result.mode} /></div>
    {result.answer ? <div className="markdown"><ReactMarkdown>{result.answer}</ReactMarkdown>
      {!result.answer.includes('\n') && result.answer_citation_ids?.map(id => <span key={id}> [{id}]</span>)}</div> :
      <p className="muted">{result.escalation ? 'The question requires human review.' : 'Retrieved source excerpts are available below.'}</p>}
    {result.escalation && <div className="escalation">
      <ShieldAlert size={19} /><div><strong>Human review requested{result.escalation.id ? ' · #' + result.escalation.id : ''}</strong>
        <p>{label(result.escalation.reason)}</p>
        <Link href={result.escalation.contact_url}>Contact support</Link></div>
    </div>}
    {citations.length > 0 && <div className="sources"><h3><BookOpen size={15} /> Sources</h3>
      {groupSources(citations).map(group => <details key={group.key} className="citation">
        <summary><span>{group.passages.map(p => '[' + p.id + ']').join(' ')}</span><span>{group.title || 'Support article'}</span>
          {group.passages.some(p => result.answer_citation_ids?.includes(p.id)) && <span className="citation-used">Cited</span>}</summary>
        <div><Link href={group.url}>Open article</Link>
          {group.passages.map(p => <p key={p.id}><strong>[{p.id}] </strong>{p.text}</p>)}</div>
      </details>)}</div>}
    {images.size > 0 && <div className="sources"><h3>Related screenshots</h3><div className="screenshots">
      {[...images].slice(0, 6).map(([url, title]) => <Screenshot key={url} url={url} title={title} />)}</div>
      {images.size > 6 && <p className="muted">Showing six previews. Open a source article for more.</p>}
    </div>}
  </div>
}

export default function Knowledge({ health }) {
  const [question, setQuestion] = useState('')
  const [messages, setMessages] = useState([])
  const [busy, setBusy] = useState(false)
  const [jobBusy, setJobBusy] = useState(false)
  const [jobMessage, setJobMessage] = useState('')
  const end = useRef(null)
  const ingestion = useRemote(knowledge.ingestion, 'ingestion', 10000)
  const job = ingestion.data
  const lastResult = messages.findLast(message => message.result)?.result
  const escalationId = lastResult?.escalation?.id ?? null
  const escalation = useRemote(knowledge.escalation, escalationId, 15000)

  async function submit(event) {
    event.preventDefault()
    const input = question.trim()
    if (!input || busy) return
    setQuestion('')
    setBusy(true)
    setMessages(previous => [...previous, { question: input }])
    try {
      const result = await knowledge.ask(input)
      setMessages(previous => previous.map((item, index) => index === previous.length - 1 ? { ...item, result } : item))
    } catch (error) {
      setMessages(previous => previous.map((item, index) => index === previous.length - 1 ? { ...item, error: error.message } : item))
    } finally {
      setBusy(false)
      requestAnimationFrame(() => end.current?.scrollIntoView({ block: 'nearest' }))
    }
  }

  async function runIngestion() {
    setJobBusy(true)
    setJobMessage('')
    try {
      await knowledge.run()
      ingestion.reload()
    } catch (error) {
      setJobMessage(error.message)
    } finally {
      setJobBusy(false)
    }
  }

  return <div className="knowledge-layout">
    <article className="panel chat">
      <div className="panel-header"><div className="row gap-3">
        <div className="tile-icon tile-small"><Sparkles size={17} /></div>
        <div><h2>Knowledge assistant</h2><p>Brilliant Directories support</p></div>
      </div><button className="button button-light" disabled={busy || !messages.length}
        onClick={() => { setMessages([]); setQuestion('') }}><Plus size={15} /> New chat</button></div>
      <div className="chat-stream" aria-live="polite">
        {messages.length === 0 ? <div className="welcome">
          <div className="welcome-icon"><Sparkles size={29} /></div>
          <h2>How can I help you today?</h2>
          <p>Ask about Brilliant Directories features, settings, or workflows. Responses include sources you can verify.</p>
          <div className="suggestions">{suggestions.map(({ icon: Icon, title, question: prompt }) =>
            <button type="button" key={title} onClick={() => setQuestion(prompt)}>
              <Icon size={17} /><span>{title}</span><ArrowRight size={15} />
            </button>)}</div>
        </div> : messages.map((message, index) => <div className="chat-turn" key={index}>
          <div className="question-bubble">{message.question}</div>
          {message.result ? <ChatResult result={message.result} /> :
            message.error ? <ErrorNotice>{message.error}</ErrorNotice> : <Loader>Searching the knowledge base…</Loader>}
        </div>)}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={submit}>
        <div className="composer-field"><input aria-label="Question" placeholder="Ask a question about Brilliant Directories…"
          maxLength={2000} value={question} onChange={event => setQuestion(event.target.value)} />
          <button className="button send-button" disabled={busy || !question.trim()} aria-label="Send question"><ArrowUp size={19} /></button></div>
        <div className="composer-note"><BookOpen size={13} /> {health?.mode ? label(health.mode) + ' mode' : 'Uses Knowledge Brain sources'}</div>
      </form>
    </article>

    <aside className="stack">
      <article className="panel side-card">
        <div className="row gap-3"><div className="tile-icon tile-small blue"><Database size={17} /></div>
          <div><h2>Knowledge ingestion</h2><p className="muted">Index and refresh status</p></div>
          <button className="icon-button ml-auto" aria-label="Refresh ingestion status" onClick={ingestion.reload}><RefreshCw size={15} /></button></div>
        {ingestion.loading && <Loader />}
        <ErrorNotice retry={ingestion.reload}>{ingestion.error || jobMessage}</ErrorNotice>
        {job && <><div className="metric-line"><span>Current status</span><Badge value={job.status} /></div>
          <div className="metric-grid"><div><strong>{job.indexed ?? 0}</strong><span>Last indexed</span></div>
            <div><strong>{(job.failed || 0) + (job.website?.failed || 0) + (job.images?.failed || 0)}</strong><span>Last failures</span></div></div>
          <div className="subtle-line"><CalendarClock size={15} /><div><strong>Next scheduled run</strong><p>{dateLabel(job.next_run_at)}</p></div></div>
          <button className="button button-light w-full" disabled={jobBusy || job.status === 'running'} onClick={runIngestion}>
            <RefreshCw size={14} className={jobBusy || job.status === 'running' ? 'animate-spin' : ''} />
            {jobBusy || job.status === 'running' ? 'Refresh running' : 'Run ingestion'}</button></>}
      </article>
      <article className="panel side-card">
        <div className="row gap-3"><div className="tile-icon tile-small amber-tile"><ShieldAlert size={17} /></div>
          <div><h2>Human escalation</h2><p className="muted">Latest chat response</p></div></div>
        <div className="subtle-line"><FileText size={16} /><div><strong>{lastResult?.escalation ?
          (escalation.data?.status ? label(escalation.data.status) : 'Review requested') +
            (escalationId ? ' · #' + escalationId : '') :
          lastResult ? 'No escalation requested' : 'No question submitted yet'}</strong>
          {lastResult?.escalation && <p>{label(lastResult.escalation.reason)}</p>}</div></div>
        {escalation.data?.resolution && <p className="muted">{escalation.data.resolution}</p>}
        <ErrorNotice retry={escalation.reload}>{escalation.error}</ErrorNotice>
      </article>
    </aside>
  </div>
}
