import { useEffect, useState } from 'react'
import { AlertCircle, ExternalLink, LoaderCircle } from 'lucide-react'
import { safeUrl } from './api'

export function useRemote(load, key, interval = 0) {
  const [revision, setRevision] = useState(0)
  const [state, setState] = useState({ key: null, data: null, error: '', loading: true })
  useEffect(() => {
    if (key === null) return
    const controller = new AbortController()
    async function fetchData() {
      try {
        const data = await load(controller.signal, key)
        if (!controller.signal.aborted) setState({ key, data, error: '', loading: false })
      } catch (error) {
        if (!controller.signal.aborted) setState(previous => ({
          key, data: previous.key === key ? previous.data : null, error: error.message, loading: false,
        }))
      }
    }
    fetchData()
    const timer = interval ? setInterval(fetchData, interval) : null
    return () => {
      controller.abort()
      if (timer) clearInterval(timer)
    }
  }, [key, revision, interval, load])
  return {
    ...(state.key === key ? state : { data: null, error: '', loading: key !== null }),
    reload: () => setRevision(value => value + 1),
  }
}

export const label = value => (value || 'unknown').replaceAll('_', ' ').replace(/^./, letter => letter.toUpperCase())

export function dateLabel(value) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}

export function Badge({ value, tone }) {
  const color = tone || (['high', 'rejected', 'failed', 'escalation_required', 'removed'].includes(value) ? 'red' :
    ['approved', 'succeeded', 'simulated_sent', 'eligible', 'added'].includes(value) ? 'green' :
    ['pending', 'medium', 'needs_review', 'needs_clarification', 'partial_failure', 'modified'].includes(value) ? 'amber' : 'violet')
  return <span className={'badge ' + color}>{label(value)}</span>
}

export function Loader({ children = 'Loading…' }) {
  return <div className="loading" role="status"><LoaderCircle className="animate-spin" size={17} />{children}</div>
}

export function ErrorNotice({ children, retry }) {
  if (!children) return null
  return <div className="error" role="alert"><AlertCircle size={17} /><span>{children}</span>
    {retry && <button className="text-button" onClick={retry}>Retry</button>}</div>
}

export function Link({ href, children, className = 'source-link' }) {
  const url = safeUrl(href)
  return url ? <a href={url} target="_blank" rel="noreferrer" className={className}>
    {children}<ExternalLink size={13} aria-hidden="true" />
  </a> : <span>{children}</span>
}

export function Empty({ icon: Icon, title, children }) {
  return <div className="empty">{Icon && <span className="tile-icon"><Icon size={23} /></span>}
    <strong>{title}</strong>{children && <p>{children}</p>}</div>
}
