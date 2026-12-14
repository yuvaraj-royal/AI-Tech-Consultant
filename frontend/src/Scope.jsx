import { useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { Check, ChevronRight, FileText, GitCompareArrows, Layers3, Plus, RefreshCw, Sparkles, Upload, X } from 'lucide-react'
import { scope } from './api'
import { Badge, dateLabel, Empty, ErrorNotice, label, Link, Loader, useRemote } from './ui'

const loadVersions = (signal, id) => scope.versions(id, signal)
const loadComparisons = (signal, id) => scope.comparisons(id, signal)

function TranscriptField({ value, onChange, id, title }) {
  const [error, setError] = useState('')
  async function read(event) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setError('')
    try {
      if (file.size > 64000) throw new Error('Choose a text file under 64 KB.')
      const text = await file.text()
      if (text.length > 16000) throw new Error('Transcripts must be 16,000 characters or fewer.')
      if (text.includes('\0')) throw new Error('Choose a plain text file.')
      onChange(text)
    } catch (failure) {
      setError(failure.message)
    }
  }
  return <div className="stack small-stack"><div className="row justify-between gap-2 flex-wrap">
    <label htmlFor={id} className="field-label">{title}</label>
    <label className="button button-light file-button"><Upload size={15} /> Upload text file
      <input type="file" accept=".txt,.md,text/plain,text/markdown" onChange={read} aria-label={'Upload ' + title.toLowerCase()} /></label>
  </div>
    <textarea id={id} rows={8} maxLength={16000} placeholder="Paste meeting notes or a transcript…" value={value}
      onChange={event => onChange(event.target.value)} />
    <span className="muted text-xs">{value.length.toLocaleString()} / 16,000 characters</span>
    <ErrorNotice>{error}</ErrorNotice>
  </div>
}

function Requirements({ items }) {
  return <div className="stack small-stack"><h3>Requirements &amp; feasibility</h3>
    {items.map(({ requirement: req, feasibility, included, exclusion }) => <details className="requirement" key={req.key}>
      <summary><span>{req.title}</span><div className="row gap-1 flex-wrap">
        <Badge value={req.priority} /><Badge value={feasibility.category} />
        {!included && <Badge value={req.action === 'out_of_scope' ? 'excluded' : 'pending clarification'} tone="amber" />}</div></summary>
      <div className="requirement-body stack small-stack">
        <p>{req.source.quote} <span className="muted">· Meeting line {req.source.line}</span></p>
        <p className="muted">{feasibility.reason}{exclusion && exclusion !== feasibility.reason && ' ' + exclusion}</p>
        {req.dependencies.length > 0 && <p>Dependencies: {req.dependencies.join(', ')}</p>}
        {req.acceptance_criteria.length > 0 && <ul>{req.acceptance_criteria.map((criterion, index) =>
          <li key={index}>{criterion.quote} <span className="muted">· Line {criterion.line}</span></li>)}</ul>}
        {feasibility.citation && <Link href={feasibility.citation.source_url}>{feasibility.citation.title}</Link>}
        {feasibility.quote && <blockquote>{feasibility.quote}</blockquote>}
      </div>
    </details>)}
  </div>
}

function Estimate({ estimate }) {
  const format = new Intl.NumberFormat(undefined, { style: 'currency', currency: estimate.currency })
  return <div className="stack small-stack"><h3>Project estimate</h3><div className="estimate-grid">
    {['low', 'likely', 'high'].map(key => <div key={key} className={key === 'likely' ? 'estimate likely' : 'estimate'}>
      <span>{label(key)}</span><strong>{format.format(Number(estimate.costs[key]))}</strong>
      <p>{estimate.total_hours[key]} hours · {estimate.working_days[key]} working days</p></div>)}
  </div><p className="muted">{format.format(Number(estimate.hourly_rate))} per hour · {estimate.productive_hours_per_day} productive hours per day</p>
    {estimate.tasks.length > 0 && <details className="history"><summary>Task-level estimates</summary>
      <div className="table-scroll"><table><thead><tr><th>Task</th><th>Low</th><th>Likely</th><th>High</th></tr></thead>
        <tbody>{estimate.tasks.map((task, index) => <tr key={index}><td>{task.name}<small>{task.requirement_key}</small></td>
          <td>{task.hours.low}h</td><td>{task.hours.likely}h</td><td>{task.hours.high}h</td></tr>)}</tbody></table></div></details>}
  </div>
}

export default function Scope() {
  const projects = useRemote(scope.list, 'projects')
  const [projectId, setProjectId] = useState(null)
  const [versionChoice, setVersionChoice] = useState(null)
  const versions = useRemote(loadVersions, projectId)
  const comparisons = useRemote(loadComparisons, projectId)
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [transcript, setTranscript] = useState('')
  const [followUp, setFollowUp] = useState('')
  const [feedback, setFeedback] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const project = projects.data?.find(item => item.id === projectId)
  const latest = versions.data?.[0]
  const version = versions.data?.find(item => item.version === versionChoice) || latest

  function select(id) {
    setProjectId(id)
    setVersionChoice(null)
    setCreating(false)
    setFollowUp('')
    setFeedback('')
    setError('')
  }

  async function action(actionName, operation, complete) {
    setBusy(actionName)
    setError('')
    try {
      const result = await operation()
      complete?.(result)
      projects.reload()
      versions.reload()
      comparisons.reload()
    } catch (failure) {
      setError(failure.message)
    } finally {
      setBusy('')
    }
  }

  return <div className="work-layout scope-layout">
    <article className="panel list-panel">
      <div className="panel-header"><div><h2>Projects</h2><p>{projects.data?.length ?? 0} recent projects</p></div>
        <button className="icon-button" onClick={projects.reload} aria-label="Refresh projects"><RefreshCw size={16} /></button></div>
      <div className="toolbar"><button className="button button-primary w-full" disabled={Boolean(busy)}
        onClick={() => { setCreating(true); setError('') }}><Plus size={16} /> New project</button></div>
      <ErrorNotice retry={projects.reload}>{projects.error}</ErrorNotice>
      {projects.loading ? <Loader /> : projects.data?.length ? <div className="item-list">{projects.data.map(item =>
        <button className={'list-item ' + (item.id === projectId && !creating ? 'selected' : '')}
          disabled={Boolean(busy)} key={item.id} onClick={() => select(item.id)}>
          <span className="tile-icon tile-small"><FileText size={16} /></span>
          <span className="list-label"><strong>{item.name}</strong><span>{dateLabel(item.created_at)}</span>
            {item.approved_version && <Badge value={'approved v' + item.approved_version} tone="green" />}</span><ChevronRight size={15} />
        </button>)}</div> : <Empty icon={Layers3} title="No projects yet" />}
    </article>
    <article className="panel inspector">
      {creating ? <>
        <div className="panel-header"><div><h2>Create project</h2><p>Start with the kickoff meeting transcript.</p></div>
          <button className="icon-button" aria-label="Cancel new project" disabled={Boolean(busy)} onClick={() => { setCreating(false); setError('') }}><X size={19} /></button></div>
        <form className="panel-body stack" onSubmit={event => {
          event.preventDefault()
          action('Creating project', () => scope.create(name.trim(), transcript), item => {
            select(item.id); setName(''); setTranscript('')
          })
        }}>
          <label className="field">Project name<input required maxLength={200} value={name} onChange={event => setName(event.target.value)} /></label>
          <TranscriptField id="kickoff" title="Meeting transcript" value={transcript} onChange={setTranscript} />
          <ErrorNotice>{error}</ErrorNotice>
          {busy && <Loader>{busy}…</Loader>}
          <div><button className="button button-primary" disabled={Boolean(busy) || !name.trim() || !transcript.trim()}><Plus size={16} /> Create project</button></div>
        </form>
      </> : projectId === null ? <Empty icon={Layers3} title="Select or create a project">Generate a scope and proposal from your meeting transcript.</Empty> :
        <><div className="panel-header"><div><h2>{project?.name || 'Project ' + projectId}</h2>
          <p>{project?.approved_version ? 'Approved baseline · v' + project.approved_version : 'No approved baseline yet'}</p></div>
          <button className="button button-primary" disabled={Boolean(busy)} onClick={() =>
            action('Generating proposal', () => scope.generate(projectId), result => setVersionChoice(result.version))}>
            <Sparkles size={16} /> Generate proposal</button></div>
          <div className="panel-body stack">
            {busy && <Loader>{busy}…</Loader>}
            <ErrorNotice>{error}</ErrorNotice>
            <ErrorNotice retry={versions.reload}>{versions.error}</ErrorNotice>
            {project && <details className="history"><summary>Original meeting transcript</summary><p className="preserve">{project.transcript}</p></details>}
            {versions.loading ? <Loader>Loading proposals…</Loader> : version ? <>
              <div className="row justify-between flex-wrap gap-2"><label className="row gap-2 field-label">Proposal version
                <select value={version.version} onChange={event => { setVersionChoice(Number(event.target.value)); setFeedback('') }}>
                  {versions.data.map(item => <option key={item.version} value={item.version}>v{item.version} · {label(item.status)}</option>)}</select></label>
                <Badge value={version.status} /></div>
              <Requirements items={version.plan.items} /><Estimate estimate={version.plan.estimate} />
              <section className="proposal"><div className="markdown"><ReactMarkdown>{version.plan.proposal}</ReactMarkdown></div></section>
              {version.feedback && <div className="notice">Review feedback: {version.feedback}</div>}
              {version.status === 'pending' && version.version === latest?.version && <div className="draft-panel stack small-stack">
                <h3>Human review</h3><label className="field">Feedback <span className="muted">(optional)</span>
                  <input maxLength={4000} value={feedback} onChange={event => setFeedback(event.target.value)} /></label>
                <div className="row flex-wrap gap-2">
                  <button className="button button-primary" disabled={Boolean(busy)} onClick={() =>
                    action('Approving proposal', () => scope.review(projectId, version.version, 'approve', feedback), () => setFeedback(''))}>
                    <Check size={16} /> Approve baseline</button>
                  <button className="button button-danger" disabled={Boolean(busy)} onClick={() =>
                    action('Rejecting proposal', () => scope.review(projectId, version.version, 'reject', feedback), () => setFeedback(''))}>
                    <X size={16} /> Reject</button></div>
              </div>}
            </> : <Empty icon={FileText} title="No proposal versions yet">Generate a proposal to see feasibility, estimates and scope.</Empty>}
            {project?.approved_version && <section className="stack follow-up">
              <h3 className="row gap-2"><GitCompareArrows size={18} /> Compare follow-up meeting</h3>
              <form className="stack small-stack" onSubmit={event => {
                event.preventDefault()
                action('Comparing transcripts', () => scope.compare(projectId, followUp), () => setFollowUp(''))
              }}>
                <TranscriptField id="follow-up" title="Follow-up transcript" value={followUp} onChange={setFollowUp} />
                <div><button className="button button-primary" disabled={Boolean(busy) || !followUp.trim()}><GitCompareArrows size={15} /> Compare with baseline</button></div>
              </form>
              <ErrorNotice retry={comparisons.reload}>{comparisons.error}</ErrorNotice>
              {comparisons.loading && <Loader />}
              {comparisons.data?.map(comparison => <details className="history" open={comparison.id === comparisons.data[0].id} key={comparison.id}>
                <summary>Baseline v{comparison.baseline_version} · {comparison.changes.length} changes · {dateLabel(comparison.created_at)}</summary>
                <div className="stack small-stack mt-3">{comparison.changes.map((change, index) => <div className="change" key={index}>
                  <div className="row flex-wrap gap-2"><Badge value={change.kind} /><strong>{change.after?.title || change.before?.title}</strong></div>
                  {change.kind === 'modified' && change.before && <p className="muted">Before: {change.before.source.quote}</p>}
                  <p>{change.source.quote} <span className="muted">· Line {change.source.line}</span></p>
                </div>)}</div>
              </details>)}
            </section>}
          </div>
        </>}
    </article>
  </div>
}
