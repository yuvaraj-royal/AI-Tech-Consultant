import { useState } from 'react'
import { ArrowLeft, ArrowRight, Check, ChevronRight, ClipboardCheck, Mail, RefreshCw, Search, Send, Sparkles, Tags, X } from 'lucide-react'
import { groupSources, inbox } from './api'
import { Badge, dateLabel, Empty, ErrorNotice, label, Link, Loader, useRemote } from './ui'

const loadList = (signal, offset) => inbox.list(signal, offset)
const loadEmail = (signal, id) => inbox.get(id, signal)
const pageSize = 100

function CategoryStats({ resource }) {
  return <article className="panel">
    <div className="panel-header"><div className="row gap-3"><div className="tile-icon tile-small"><ClipboardCheck size={17} /></div>
      <div><h2>Autonomous sending</h2><p>Eligibility by category · simulated delivery</p></div></div>
      <button className="icon-button" aria-label="Refresh category statistics" onClick={resource.reload}><RefreshCw size={16} /></button></div>
    <ErrorNotice retry={resource.reload}>{resource.error}</ErrorNotice>
    {resource.loading && <Loader />}
    {resource.data && <div className="stats-grid">{resource.data.map(item => <div className="stat-card" key={item.category}>
      <div className="row justify-between gap-2"><strong>{label(item.category)}</strong>
        <Badge value={item.eligible ? 'eligible' : 'in_training'} /></div>
      <div className="progress" role="progressbar" aria-label={label(item.category) + ' approval streak'}
        aria-valuemin={0} aria-valuemax={item.threshold} aria-valuenow={Math.min(item.streak, item.threshold)}>
        <span style={{ width: Math.min(100, item.streak / item.threshold * 100) + '%' }} /></div>
      <p>{item.streak} / {item.threshold} approved sends · {item.autonomous_enabled ? 'Simulation enabled' : 'Manual review enabled'}</p>
    </div>)}</div>}
  </article>
}

export default function Inbox() {
  const [offset, setOffset] = useState(0)
  const list = useRemote(loadList, offset)
  const stats = useRemote(inbox.stats, 'stats', 15000)
  const [selected, setSelected] = useState(null)
  const detail = useRemote(loadEmail, selected)
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('all')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [edit, setEdit] = useState(null)
  const [feedback, setFeedback] = useState('')
  const email = detail.data
  const current = email?.drafts?.find(draft => draft.version === email.draft_version)
  const canEdit = email && email.status !== 'simulated_sent'
  const canApprove = email?.status === 'needs_review' && current && !email.approval_blocked
  const rows = (list.data || []).filter(row => {
    const matches = (row.subject + ' ' + row.sender).toLowerCase().includes(search.trim().toLowerCase())
    return matches && (filter === 'all' || (filter === 'high' ? row.classification?.risk === 'high' : row.status === filter))
  })

  function select(id) {
    if (busy) return
    setSelected(id)
    setEdit(null)
    setFeedback('')
    setError('')
    setNotice('')
  }

  async function action(name, operation) {
    setError('')
    setNotice('')
    setBusy(name)
    try {
      const result = await operation()
      if (name === 'Generating draft') {
        setNotice(result.status === 'simulated_sent' ? 'Reply automatically sent in simulation.' :
          result.reason ? label(result.reason) + '. Human review is required.' : 'Draft is ready for review.')
      } else if (name === 'Simulating send') setNotice('Send recorded in simulation.')
      setEdit(null)
      setFeedback('')
      detail.reload()
      list.reload()
      stats.reload()
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy('')
    }
  }

  return <div className="stack">
    <div className="work-layout">
      <article className="panel list-panel">
        <div className="panel-header"><div><h2>Customer inbox</h2><p>{list.data?.length ?? 0} emails on this page</p></div>
          <button className="icon-button" onClick={list.reload} aria-label="Refresh inbox"><RefreshCw size={16} /></button></div>
        <div className="toolbar">
          <label className="search"><Search size={16} /><input aria-label="Search emails" placeholder="Search emails…" value={search}
            onChange={event => setSearch(event.target.value)} /></label>
          <select aria-label="Filter emails" value={filter} onChange={event => setFilter(event.target.value)}>
            <option value="all">All</option><option value="new">New</option><option value="needs_review">Needs review</option>
            <option value="high">High risk</option><option value="approved">Approved</option><option value="simulated_sent">Sent</option>
          </select>
        </div>
        <ErrorNotice retry={list.reload}>{list.error}</ErrorNotice>
        {list.loading ? <Loader /> : rows.length === 0 ? <Empty icon={Mail} title="No matching emails" /> :
          <div className="item-list">{rows.map(row =>
            <button key={row.id} disabled={Boolean(busy)} onClick={() => select(row.id)}
              className={'list-item ' + (selected === row.id ? 'selected' : '')}>
              <span className="letter-icon">{row.sender.slice(0, 1).toUpperCase()}</span>
              <span className="list-label"><strong>{row.subject}</strong><span>{row.sender}</span>
                <span className="row gap-1 flex-wrap">{row.classification && <>
                  <Badge value={row.classification.category} />
                  {row.classification.risk === 'high' && <Badge value="high risk" tone="red" />}</>}
                  <Badge value={row.status} /></span></span>
              <ChevronRight size={15} /></button>)}</div>}
        {(offset > 0 || list.data?.length === pageSize) && <div className="toolbar justify-between">
          <button className="button button-light" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - pageSize))}><ArrowLeft size={14} /> Previous</button>
          <button className="button button-light" disabled={list.data?.length !== pageSize} onClick={() => setOffset(offset + pageSize)}>Next <ArrowRight size={14} /></button>
        </div>}
      </article>

      <article className="panel inspector">
        {selected === null ? <Empty icon={Mail} title="Select an email">Open an email to inspect its classification or prepare a reply.</Empty> :
          detail.loading ? <Loader>Loading email…</Loader> : <>
            <ErrorNotice retry={detail.reload}>{detail.error}</ErrorNotice>
            {email && <><div className="panel-header"><div><h2>{email.subject}</h2><p>{email.sender} · {dateLabel(email.created_at)}</p></div>
              <Badge value={email.status} /></div>
              <div className="panel-body stack">
                {email.classification && <div className="classification">
                  <div><span>Category</span><Badge value={email.classification.category} /></div>
                  <div><span>Urgency</span><Badge value={email.classification.urgency} /></div>
                  <div><span>Risk</span><Badge value={email.classification.risk} /></div>
                  {email.classification.flags?.length > 0 && <p>Flagged for {email.classification.flags.map(label).join(', ')}.</p>}
                </div>}
                <div className="email-body">{email.body}</div>
                <div className="row flex-wrap gap-2">
                  <button className="button button-light" disabled={Boolean(busy)} onClick={() => action('Classifying', () => inbox.classify(email.id))}><Tags size={16} /> Classify</button>
                  <button className="button button-primary" disabled={Boolean(busy) || edit !== null || ['approved', 'simulated_sent'].includes(email.status)}
                    onClick={() => action('Generating draft', () => inbox.draft(email.id))}><Sparkles size={16} />
                    {email.status === 'needs_review' && email.approval_blocked ? 'Retry generation' : current ? 'Regenerate reply' : 'Generate reply'}</button>
                </div>
                {busy && <Loader>{busy}…</Loader>}
                <ErrorNotice>{error}</ErrorNotice>
                {notice && <div className="notice" role="status">{notice}</div>}
                {(current || email.status === 'needs_review' || edit !== null) && <div className="draft-panel stack">
                  <div className="row justify-between flex-wrap gap-2"><h3>Reply draft {current && '· v' + current.version}</h3>
                    {current && <Badge value={current.kind} />}</div>
                  {edit !== null ? <label className="field">Edit reply<textarea rows={8} maxLength={12000} value={edit}
                    onChange={event => setEdit(event.target.value)} /></label> :
                    current ? <div className="email-body">{current.body}</div> : <p className="muted">No grounded draft is available. A reviewer can write one.</p>}
                  {current && email.approval_blocked && <p role="status">This earlier draft is blocked. Retry generation or edit it before approval.</p>}
                  {current?.citations?.length > 0 && <div className="stack small-stack">{groupSources(current.citations).map(group =>
                    <Link key={group.key} href={group.url}>{group.passages.map(p => '[' + p.id + ']').join(' ')} {group.title}</Link>)}</div>}
                  {canEdit && <label className="field">Review feedback <span className="muted">(optional)</span>
                    <input maxLength={4000} value={feedback} onChange={event => setFeedback(event.target.value)}
                      placeholder="Add a note for the review history" /></label>}
                  <div className="row gap-2 flex-wrap">
                    {edit !== null ? <>
                      <button className="button button-primary" disabled={Boolean(busy) || !edit.trim() || edit === current?.body}
                        onClick={() => action('Saving edit', () => inbox.review(email.id, email.draft_version, 'edit', edit, feedback))}>Save new version</button>
                      <button className="button button-light" disabled={Boolean(busy)} onClick={() => setEdit(null)}>Cancel</button>
                    </> : <>
                      {canEdit && <button className="button button-light" disabled={Boolean(busy)} onClick={() => setEdit(current?.body || '')}>{current ? 'Edit draft' : 'Write reply'}</button>}
                      {canApprove && <button className="button button-primary" disabled={Boolean(busy)}
                        onClick={() => action('Approving', () => inbox.review(email.id, current.version, 'approve', null, feedback))}><Check size={15} /> Approve</button>}
                      {email.status === 'needs_review' && <button className="button button-danger" disabled={Boolean(busy)}
                        onClick={() => action('Rejecting', () => inbox.review(email.id, email.draft_version, 'reject', null, feedback))}><X size={15} /> Reject</button>}
                      {email.status === 'approved' && <button className="button button-primary" disabled={Boolean(busy)}
                        onClick={() => action('Simulating send', () => inbox.send(email.id, email.draft_version))}><Send size={15} /> Simulate send</button>}
                    </>}
                  </div>
                </div>}
                {email.reviews?.length > 0 && <details className="history"><summary>Review history ({email.reviews.length})</summary>
                  {email.reviews.map((review, index) => <p key={index}>{label(review.action)} · v{review.version} · {dateLabel(review.created_at)}{review.feedback && ' — ' + review.feedback}</p>)}</details>}
              </div></>}
          </>}
      </article>
    </div>
    <CategoryStats resource={stats} />
  </div>
}
