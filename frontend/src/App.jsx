import { useEffect, useState } from 'react'
import { BrainCircuit, ChevronRight, CircleHelp, Layers3, Mail, Menu, MessageSquare, PanelTop, X } from 'lucide-react'
import { request, services } from './api'
import { useRemote } from './ui'
import Knowledge from './Knowledge'
import Inbox from './Inbox'
import Scope from './Scope'

const pages = [
  { key: 'knowledge', name: 'Knowledge Chat', description: 'Ask questions and find answers backed by your knowledge base.', icon: MessageSquare, component: Knowledge },
  { key: 'inbox', name: 'Inbox Agent', description: 'Triage emails and review AI-assisted replies.', icon: Mail, component: Inbox },
  { key: 'scope', name: 'Meeting to Scope', description: 'Turn meeting transcripts into reviewed project proposals.', icon: Layers3, component: Scope },
]
const loadHealth = async signal => Object.fromEntries(await Promise.all(Object.keys(services).map(async service => {
  try { return [service, await request(service, '/health', { signal })] }
  catch { return [service, null] }
})))
const readHash = () => pages.some(page => page.key === location.hash.slice(1)) ? location.hash.slice(1) : 'knowledge'

export default function App() {
  const [active, setActive] = useState(readHash)
  const [visited, setVisited] = useState(() => [readHash()])
  const [menu, setMenu] = useState(false)
  const health = useRemote(loadHealth, 'health', 20000)
  useEffect(() => {
    const change = () => {
      const page = readHash()
      setActive(page)
      setVisited(previous => previous.includes(page) ? previous : [...previous, page])
      setMenu(false)
    }
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  const current = pages.find(page => page.key === active)
  const online = health.data ? Object.values(health.data).filter(Boolean).length : null
  return <div className="shell">
    {menu && <button aria-label="Close navigation" className="mobile-overlay" onClick={() => setMenu(false)} />}
    <aside className={'sidebar ' + (menu ? 'open' : '')}>
      <div className="brand-block">
        <div className="brand-logo"><BrainCircuit size={22} /></div>
        <div><strong>AI Tech Consultant</strong><span>Consultant workspace</span></div>
        <button className="icon-button mobile-close" aria-label="Close menu" onClick={() => setMenu(false)}><X size={20} /></button>
      </div>
      <div className="nav-label">WORKSPACE</div>
      <nav aria-label="Workspace">{pages.map(({ key, name, icon: Icon }) =>
        <a href={'#' + key} key={key} onClick={() => setMenu(false)} className={key === active ? 'nav-link active' : 'nav-link'}
          aria-current={key === active ? 'page' : undefined}><Icon size={18} /><span>{name}</span>
          {key === active && <ChevronRight size={15} className="nav-arrow" />}</a>)}</nav>
      <div className="sidebar-bottom">
        <div className="sidebar-status">
          <div><PanelTop size={16} /><strong>Service connections</strong></div>
          {Object.entries(services).map(([key, title]) => <div className="service-row" key={key}><span>{title}</span>
            <i className={'status-dot ' + (health.data ? health.data[key] ? 'online' : 'offline' : '')} aria-label={health.data ? health.data[key] ? 'Online' : 'Unavailable' : 'Checking'} /></div>)}
        </div>
        <a className="help-link" href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer"><CircleHelp size={16} /> Knowledge API docs</a>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <button className="icon-button mobile-toggle" aria-label="Open navigation" onClick={() => setMenu(true)}><Menu size={22} /></button>
        <div className="breadcrumb"><span>Workspace</span><ChevronRight size={14} /><strong>{current.name}</strong></div>
        <div className="top-status"><i className={'status-dot ' + (online === 3 ? 'online' : online === null ? '' : 'offline')} />
          {online === null ? 'Checking services' : online === 3 ? 'All services online' : online + ' of 3 services online'}</div>
      </header>
      <main className="main-content">
        <div className="page-heading"><div className="page-icon"><current.icon size={22} /></div>
          <div><h1>{current.name}</h1><p>{current.description}</p></div></div>
        {pages.filter(page => visited.includes(page.key)).map(({ key, component: Screen }) =>
          <section key={key} hidden={active !== key} aria-label={pages.find(page => page.key === key).name}><Screen health={health.data?.[key]} /></section>)}
      </main>
    </div>
  </div>
}
