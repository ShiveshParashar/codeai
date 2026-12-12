import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { Activity, FolderGit2, GitPullRequest, GitCompare, LoaderCircle } from 'lucide-react'
import type { GraphEdge, GraphNode } from './DependencyGraph'

const DependencyGraph = lazy(() => import('./DependencyGraph'))

type ImpactResult = {
  title: string
  kind: 'pull_request' | 'comparison'
  base: string
  head: string
  summary: string
  summary_source: 'ai' | 'rule-based'
  changed_files: { path: string; status: string; additions: number; deletions: number; in_graph: boolean; functions: string[] }[]
  changed_functions: { name: string; path: string }[]
  impacted_files: { path: string; distance: number; entry_point: boolean; test: boolean }[]
  impacted_functions: { name: string; path: string; distance: number }[]
  entry_points: string[]
  tests: string[]
  stats: { changed_files: number; changed_functions: number; impacted_files: number; direct_dependents: number; entry_points: number; test_files: number; files_not_in_graph: number }
  graph: { nodes: GraphNode[]; edges: GraphEdge[]; note?: string }
}

type Mode = 'pr' | 'compare'

async function analyze(body: object): Promise<ImpactResult> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), 180000)
  try {
    const response = await fetch('/api/impact/analyze', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: controller.signal })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(data.detail || 'The analysis failed')
    return data
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('The analysis timed out. Try a smaller change.')
    throw error
  } finally {
    window.clearTimeout(timer)
  }
}

export default function ImpactAnalyzer({ repoId, repoName, dark, onConnect }: { repoId: string; repoName: string; dark: boolean; onConnect: () => void }) {
  const [mode, setMode] = useState<Mode>('pr')
  const [prUrl, setPrUrl] = useState('')
  const [base, setBase] = useState('')
  const [head, setHead] = useState('')
  const [token, setToken] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<ImpactResult | null>(null)
  const [selected, setSelected] = useState<GraphNode | null>(null)

  useEffect(() => { setResult(null); setError(''); setSelected(null) }, [repoId])

  const run = async (event: React.FormEvent) => {
    event.preventDefault()
    setError(''); setSelected(null)
    if (mode === 'pr' && !prUrl.trim()) { setError('Paste a GitHub pull request URL.'); return }
    if (mode === 'compare' && !head.trim()) { setError('Enter the head branch or commit to compare.'); return }
    setLoading(true)
    try {
      setResult(await analyze({
        repo_id: repoId,
        access_token: token.trim() || undefined,
        ...(mode === 'pr' ? { pr_url: prUrl.trim() } : { base: base.trim(), head: head.trim() }),
      }))
    } catch (err) {
      setResult(null)
      setError(err instanceof Error ? err.message : 'The analysis failed')
    } finally {
      setLoading(false)
    }
  }

  const stats = result?.stats
  const graphNodes = useMemo(() => result?.graph.nodes ?? [], [result])
  const graphEdges = useMemo(() => result?.graph.edges ?? [], [result])

  if (!repoId) {
    return <section className="impact-page"><div className="chat-disabled"><Activity size={28} /><h2>Connect a repo first</h2><p className="muted">Connect a repository, then analyse a pull request or a branch against it.</p><button className="primary-button" onClick={onConnect}>Go to connector</button></div></section>
  }

  return <section className="impact-page">
    <form className="filter-card impact-form" onSubmit={run}>
      <div>
        <div className="eyebrow">Change impact</div>
        <h1>Impact Analyzer</h1>
        <p className="muted">See what a change touches and what depends on it in <b>{repoName || 'this repository'}</b>.</p>
      </div>
      <div className="impact-modes" role="tablist">
        <button type="button" role="tab" aria-selected={mode === 'pr'} className={mode === 'pr' ? 'mode active' : 'mode'} onClick={() => setMode('pr')}><GitPullRequest size={15} />Pull request</button>
        <button type="button" role="tab" aria-selected={mode === 'compare'} className={mode === 'compare' ? 'mode active' : 'mode'} onClick={() => setMode('compare')}><GitCompare size={15} />Compare branches or commits</button>
      </div>
      {mode === 'pr'
        ? <input value={prUrl} onChange={event => setPrUrl(event.target.value)} placeholder="https://github.com/owner/repo/pull/123" aria-label="Pull request URL" />
        : <div className="impact-compare">
            <input value={base} onChange={event => setBase(event.target.value)} placeholder="Base (default: the connected branch)" aria-label="Base branch or commit" />
            <span>…</span>
            <input value={head} onChange={event => setHead(event.target.value)} placeholder="Head branch or commit" aria-label="Head branch or commit" />
          </div>}
      <div className="impact-actions">
        <input type="password" value={token} onChange={event => setToken(event.target.value)} placeholder="GitHub token (only for private repos)" aria-label="GitHub access token" autoComplete="off" />
        <button className="primary-button" type="submit" disabled={loading}>{loading ? <><LoaderCircle className="spin" size={15} />Analysing…</> : <><Activity size={15} />Analyse impact</>}</button>
      </div>
      {error && <div className="impact-error" role="alert">{error}</div>}
    </form>

    {!result && !loading && !error && <div className="graph-card"><div className="empty-state"><div><Activity size={26} /></div><h2>Nothing analysed yet</h2><p>Paste a pull request URL, or compare two branches or commits. Changed code shows in red, everything that depends on it in orange.</p></div></div>}

    {result && stats && <>
      <div className="impact-summary">
        <div className="impact-summary-head"><b>{result.title}</b><span>{result.base} → {result.head}</span><em className={`source ${result.summary_source}`}>{result.summary_source === 'ai' ? 'AI summary' : 'Auto summary'}</em></div>
        <p>{result.summary}</p>
      </div>

      <div className="summary-grid impact-stats">
        <div className="summary-card"><span>Changed files</span><strong>{stats.changed_files}</strong></div>
        <div className="summary-card"><span>Changed functions</span><strong>{stats.changed_functions}</strong></div>
        <div className="summary-card warn"><span>Files affected</span><strong>{stats.impacted_files}</strong></div>
        <div className="summary-card warn"><span>Entry points hit</span><strong>{stats.entry_points}</strong></div>
        <div className="summary-card"><span>Tests referencing</span><strong>{stats.test_files}</strong></div>
      </div>

      <div className="impact-body">
        <div className="graph-card">
          <div className="card-header"><div><h2>Impact graph</h2><p>Red is changed, orange depends on it. Arrows point from the importer to the file it imports.{result.graph.note ? ` ${result.graph.note}` : ''}</p></div>
            <div className="legend"><span><i className="legend-node" style={{ background: '#dc2626' }} />Changed</span><span><i className="legend-node" style={{ background: '#ea580c' }} />Depends on it</span></div></div>
          {graphNodes.length
            ? <div className="graph-scroll"><Suspense fallback={<div className="empty-state"><LoaderCircle className="spin" size={28} /></div>}><DependencyGraph fit dark={dark} nodes={graphNodes} edges={graphEdges} onNodeClick={setSelected} /></Suspense></div>
            : <div className="empty-state"><div><FolderGit2 size={26} /></div><h2>Nothing to draw</h2><p>None of the changed files are part of the connected clone's graph.</p></div>}
        </div>

        <aside className="details-panel impact-lists">
          {selected && <div className="impact-selected"><b>{selected.label}</b><span>{selected.impact === 'changed' ? 'Changed' : 'Affected'} · {selected.path}</span></div>}
          <h2>Changed</h2>
          <ul className="detail-list">{result.changed_files.map(file => <li key={file.path}><code>{file.path}</code> <span className="muted">· {file.status} +{file.additions} −{file.deletions}{!file.in_graph && file.status !== 'removed' ? ' · new' : ''}</span>{file.functions.length > 0 && <div className="impact-fns">{file.functions.slice(0, 8).map(fn => <em key={fn}>{fn}()</em>)}{file.functions.length > 8 && <em>+{file.functions.length - 8}</em>}</div>}</li>)}</ul>
          <h2>Affected ({stats.impacted_files})</h2>
          {result.impacted_files.length
            ? <ul className="detail-list">{result.impacted_files.slice(0, 40).map(file => <li key={file.path}><code>{file.path}</code> <span className="muted">· {file.distance === 1 ? 'direct' : `${file.distance} hops`}</span>{file.entry_point && <span className="tag entry">entry point</span>}{file.test && <span className="tag test">test</span>}</li>)}{result.impacted_files.length > 40 && <li className="muted">+{result.impacted_files.length - 40} more</li>}</ul>
            : <p className="muted">Nothing else depends on these files.</p>}
          <h2>Tests ({stats.test_files})</h2>
          {result.tests.length ? <ul className="detail-list">{result.tests.slice(0, 15).map(path => <li key={path}><code>{path}</code></li>)}</ul> : <p className="muted">No tests reference this change.</p>}
          <small className="muted">Dependents come from the connected clone's import and call graph (Python and JS/TS imports, name-based calls), so they are a close estimate, not a guarantee.</small>
        </aside>
      </div>
    </>}
  </section>
}
