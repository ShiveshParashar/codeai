import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { ArrowLeft, ArrowRight, Compass, FolderGit2, LoaderCircle, RotateCcw } from 'lucide-react'
import type { GraphEdge, GraphNode } from './DependencyGraph'

const DependencyGraph = lazy(() => import('./DependencyGraph'))

type Stop = {
  id: string
  number: number
  path: string
  role: string
  layer: string
  title: string
  text: string
  citations: { path: string; line: number; label: string }[]
  imports: number
  imported_by: number
}
type Tour = { repository: string; stops: Stop[]; graph: { nodes: GraphNode[]; edges: GraphEdge[] }; source: 'ai' | 'ai+rules' | 'rule-based' }

// Citations like app/__init__.py:31 must show as code: markdown would read __init__ as bold.
function markdownSafe(text: string) {
  return text.split(/(`[^`]*`)/g).map(part => part.startsWith('`') && part.endsWith('`') && part.length > 1
    ? part
    : part.replace(/([\w./@-]+\.[A-Za-z0-9]+:\d+(?:-\d+)?)/g, '`$1`').split(/(`[^`]*`)/g)
      .map(piece => piece.startsWith('`') ? piece : piece.replace(/_/g, '\\_')).join('')).join('')
}

async function generate(repoId: string): Promise<Tour> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), 120000)
  try {
    const response = await fetch('/api/tour/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ repo_id: repoId }), signal: controller.signal })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(data.detail || 'Could not build the tour')
    return data
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('Building the tour timed out. Please try again.')
    throw error
  } finally {
    window.clearTimeout(timer)
  }
}

export default function TourGuide({ repoId, repoName, dark, autoStart, onAutoStarted, onConnect }: { repoId: string; repoName: string; dark: boolean; autoStart: boolean; onAutoStarted: () => void; onConnect: () => void }) {
  const [tour, setTour] = useState<Tour | null>(null)
  const [step, setStep] = useState(-1)          // -1 = overview, 0.. = stop index
  const [finished, setFinished] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const requested = useRef('')

  const begin = useCallback(async () => {
    if (!repoId) return
    setLoading(true); setError(''); setFinished(false)
    try {
      const data = await generate(repoId)
      setTour(data)
      setStep(0)
    } catch (err) {
      setTour(null)
      setError(err instanceof Error ? err.message : 'Could not build the tour')
    } finally {
      setLoading(false)
    }
  }, [repoId])

  useEffect(() => { setTour(null); setStep(-1); setFinished(false); setError(''); requested.current = '' }, [repoId])

  useEffect(() => {
    if (autoStart && repoId && requested.current !== repoId) {
      requested.current = repoId
      onAutoStarted()
      begin()
    }
  }, [autoStart, repoId, begin, onAutoStarted])

  const total = tour?.stops.length ?? 0
  const stop = tour && step >= 0 ? tour.stops[step] : null

  const next = useCallback(() => {
    if (!tour) return
    if (step >= tour.stops.length - 1) { setStep(-1); setFinished(true) } else { setFinished(false); setStep(step + 1) }
  }, [tour, step])
  const back = useCallback(() => { if (step > 0) setStep(step - 1) }, [step])

  useEffect(() => {
    if (!tour) return
    const onKey = (event: KeyboardEvent) => {
      const tag = (event.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA') return
      if (event.key === 'ArrowRight') next()
      else if (event.key === 'ArrowLeft') back()
      else if (event.key === 'Escape') setStep(-1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [tour, next, back])

  if (!repoId) {
    return <section className="tour-page"><div className="chat-disabled"><Compass size={28} /><h2>Connect a repo first</h2><p className="muted">Connect a repository and CodeMind will walk you through it, stop by stop.</p><button className="primary-button" onClick={onConnect}>Go to connector</button></div></section>
  }

  return <section className="tour-page">
    <div className="tour-head">
      <div>
        <div className="eyebrow">Guided tour</div>
        <h1>Meet {repoName || 'the codebase'}</h1>
        <p className="muted">A guided walk from the entry point through routing, core logic and the data layer.</p>
      </div>
      <button className="primary-button" onClick={begin} disabled={loading}>
        {loading ? <><LoaderCircle className="spin" size={15} />Planning the tour…</> : tour ? <><RotateCcw size={15} />Restart tour</> : <><Compass size={15} />Start tour</>}
      </button>
    </div>
    {error && <div className="impact-error" role="alert">{error}</div>}

    {!tour && !loading && !error && <div className="graph-card"><div className="empty-state"><div><Compass size={26} /></div><h2>Ready when you are</h2><p>Press Start tour. The graph will fly to the entry point and explain each stop in plain language.</p></div></div>}
    {loading && <div className="graph-card"><div className="empty-state"><LoaderCircle className="spin" size={28} /><h2>Planning your tour…</h2><p>Finding the entry point, the main layers and the code everything depends on.</p></div></div>}

    {tour && !loading && <div className="tour-body">
      <div className="graph-card">
        <div className="card-header"><div><h2>Codebase map</h2><p>Numbered files are the tour stops. Faded files are their neighbours.</p></div>
          <div className="legend"><span><i className="legend-node" style={{ background: '#f59e0b' }} />Current stop</span><span><i className="legend-node" style={{ background: '#3b82f6' }} />File</span></div></div>
        <div className="graph-scroll"><Suspense fallback={<div className="empty-state"><LoaderCircle className="spin" size={28} /></div>}>
          <DependencyGraph fit dark={dark} nodes={tour.graph.nodes} edges={tour.graph.edges} focusId={stop ? stop.id : ''} onNodeClick={node => { const index = tour.stops.findIndex(item => item.id === node.id); if (index >= 0) { setFinished(false); setStep(index) } }} />
        </Suspense></div>
      </div>

      <aside className="tour-panel" aria-live="polite">
        {stop ? <>
          <div className="tour-progress"><span>Stop {stop.number} of {total}</span><div className="dots">{tour.stops.map((item, index) => <button key={item.id} className={index === step ? 'dot active' : index < step ? 'dot done' : 'dot'} aria-label={`Go to stop ${item.number}: ${item.title}`} onClick={() => { setFinished(false); setStep(index) }} />)}</div></div>
          <span className={`tour-role ${stop.role}`}>{stop.layer}</span>
          <h2>{stop.title}</h2>
          <div className="tour-text"><ReactMarkdown>{markdownSafe(stop.text)}</ReactMarkdown></div>
          <div className="tour-cites">{stop.citations.map(cite => <code key={`${cite.path}:${cite.line}`} title={cite.label}>{cite.path}:{cite.line}</code>)}</div>
          <div className="tour-meta">{stop.imported_by} file{stop.imported_by === 1 ? '' : 's'} import it · it imports {stop.imports}</div>
          <div className="tour-nav">
            <button className="secondary-button" onClick={back} disabled={step === 0}><ArrowLeft size={15} />Back</button>
            <button className="primary-button" onClick={next}>{step === total - 1 ? 'Finish' : 'Next'}<ArrowRight size={15} /></button>
          </div>
          <small className="muted">Tip: use the arrow keys, or click a numbered file on the map.</small>
        </> : <>
          <div className="tour-progress"><span>{finished ? 'Tour complete' : 'Overview'}</span></div>
          <h2>{finished ? 'That is the tour' : `${total} stops`}</h2>
          <p className="muted">{finished ? `You have seen how ${repoName || 'the app'} starts, how requests move through it and where its data lives. Ask the AI Agent about anything you want to go deeper on.` : 'Pick a stop to fly to it, or start from the beginning.'}</p>
          <ol className="tour-list">{tour.stops.map((item, index) => <li key={item.id}><button onClick={() => { setFinished(false); setStep(index) }}><b>{item.number}.</b> {item.title}<span>{item.layer}</span></button></li>)}</ol>
          <button className="primary-button" onClick={() => { setFinished(false); setStep(0) }}>{finished ? 'Take it again' : 'Begin'}<ArrowRight size={15} /></button>
          <small className="muted">{tour.source === 'rule-based' ? 'Explanations are generated from the code structure.' : 'Explanations are written by AI from the code structure.'} <FolderGit2 size={11} style={{ verticalAlign: '-1px' }} /></small>
        </>}
      </aside>
    </div>}
  </section>
}
