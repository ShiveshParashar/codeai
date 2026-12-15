import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import { Moon, Sun, Activity, Compass, GitFork, FolderGit2, Search, Bot, Printer, Download, RefreshCw, Check, Send, ChevronRight, LoaderCircle } from 'lucide-react'
import 'highlight.js/styles/github-dark.css'
import type { GraphEdge, GraphNode } from './DependencyGraph'

const DependencyGraph = lazy(() => import('./DependencyGraph'))
const ImpactAnalyzer = lazy(() => import('./ImpactAnalyzer'))
const TourGuide = lazy(() => import('./TourGuide'))

type Tab = 'connect' | 'filter' | 'impact' | 'tour' | 'agent'
type Step = { tool: string; input: string }
type CycleSummary = { status: string; counts: { imports: number; calls: number; recursion: number }; cycles: { kind: string; size: number; example: string[] }[]; truncated: boolean }
type ChatMessage = { role: 'user' | 'assistant'; content: string; sources?: Source[]; steps?: Step[]; suggestions?: string[] }
type Source = { name?: string; path?: string; type?: string }

const GRAPH_TIMEOUT_MS = 600000
const requestJson = async (url: string, options?: RequestInit, timeoutMs = 60000) => {
  const controller = new AbortController()
  const timeoutId = window.setTimeout(() => controller.abort(), timeoutMs)
  try {
    const response = await fetch(url, { ...options, signal: controller.signal })
    const data = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(data.detail || data.message || 'Request failed')
    return data
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error('The request timed out. Please try again.')
    }
    throw error
  } finally {
    window.clearTimeout(timeoutId)
  }
}

function App() {
  const [tab, setTab] = useState<Tab>('connect')
  const [dark, setDark] = useState(() => localStorage.getItem('repo-theme') === 'dark')
  const [repoUrl, setRepoUrl] = useState('')
  const [branch, setBranch] = useState('')
  const [token, setToken] = useState('')
  const [repoId, setRepoId] = useState('')
  const [repoName, setRepoName] = useState('')
  const [connectLoading, setConnectLoading] = useState(false)
  const [connectStatus, setConnectStatus] = useState('')
  const [connectError, setConnectError] = useState('')
  const [fullGraph, setFullGraph] = useState<{ nodes: GraphNode[]; edges: GraphEdge[] }>({ nodes: [], edges: [] })
  const [summary, setSummary] = useState({ files: 0, folders: 0 })
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const loadingNodes = useRef(new Set<string>())
  const filterExport = useRef<(() => string | null) | null>(null)
  const [query, setQuery] = useState('')
  const [filterLoading, setFilterLoading] = useState(false)
  const [filterError, setFilterError] = useState('')
  const [filteredGraph, setFilteredGraph] = useState<{ nodes: GraphNode[]; edges: GraphEdge[]; targets?: string[] }>({ nodes: [], edges: [] })
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null)
  const [tourAutoStart, setTourAutoStart] = useState(false)
  const [cycleSummary, setCycleSummary] = useState<CycleSummary | null>(null)
  const [selectedSymbol, setSelectedSymbol] = useState<GraphNode | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [question, setQuestion] = useState('')
  const [chatLoading, setChatLoading] = useState(false)

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    localStorage.setItem('repo-theme', dark ? 'dark' : 'light')
  }, [dark])

  // No residue on refresh: drop saved state and delete the repo clone from this tab's session.
  useEffect(() => {
    localStorage.removeItem('repo_id'); localStorage.removeItem('repo_name')
    const stale = sessionStorage.getItem('session_repo_id')
    if (stale) { cleanupRepo(stale); sessionStorage.removeItem('session_repo_id') }
    const onLeave = () => { const id = sessionStorage.getItem('session_repo_id'); if (id) cleanupRepo(id) }
    window.addEventListener('pagehide', onLeave)
    return () => window.removeEventListener('pagehide', onLeave)
  }, [])

  // The graph starts with the top level only; folders and files load their
  // children when clicked, so very large repositories stay fast.
  const loadFullGraph = async (id: string) => {
    try {
      setConnectStatus('Building dependency graph… large repositories can take a few minutes')
      const graph = await requestJson(`/api/repo/graph?repo_id=${encodeURIComponent(id)}`, undefined, GRAPH_TIMEOUT_MS)
      setConnectStatus('Repository connected successfully')
      setFullGraph({ nodes: graph.nodes || [], edges: graph.edges || [] })
      setExpanded(new Set([id]))
      setSummary({ files: graph.number_of_files ?? 0, folders: graph.number_of_folders ?? 0 })
    } catch (error) {
      setConnectError(error instanceof Error ? error.message : 'Unable to load dependency graph')
    }
  }

  const mergeGraph = (previous: { nodes: GraphNode[]; edges: GraphEdge[] }, nodes: GraphNode[], edges: GraphEdge[]) => ({
    nodes: [...new Map([...previous.nodes, ...nodes].map(node => [node.id, node])).values()],
    edges: [...new Map([...previous.edges, ...edges].map(edge => [`${edge.from}->${edge.to}`, edge])).values()],
  })

  const findCycles = async () => {
    if (!repoId) { setFilterError('Connect a repository first.'); return }
    setFilterLoading(true); setFilterError(''); setSelectedNode(null); setQuery('cycles')
    try {
      const data = await requestJson(`/api/graph/cycles?repo_id=${encodeURIComponent(repoId)}`, undefined, 120000)
      setCycleSummary({ status: data.status, counts: data.counts, cycles: data.cycles || [], truncated: Boolean(data.truncated) })
      setFilteredGraph({ nodes: data.nodes || [], edges: data.edges || [], targets: data.targets || [] })
    } catch (error) {
      setCycleSummary(null); setFilteredGraph({ nodes: [], edges: [] }); setFilterError(error instanceof Error ? error.message : 'Unable to analyse cycles')
    } finally { setFilterLoading(false) }
  }

  const printFilteredGraph = () => {
    const image = filterExport.current?.()
    if (!image) { setFilterError('Nothing to print yet. Run a filter first.'); return }
    const escape = (text: string) => text.replace(/[&<>"]/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[char] as string))
    const legend = [['Repository', '#ef4444'], ['Folder', '#14b8a6'], ['File', '#3b82f6'], ['Class', '#ec4899'], ['Function', '#8b5cf6'], ['Target', '#f59e0b']]
      .map(([label, color]) => `<span><i style="background:${color}"></i>${label}</span>`).join('')
    const targets = filteredGraph.targets?.length ?? 0
    const popup = window.open('', '_blank')
    if (!popup) { setFilterError('Allow pop-ups for this site to print the graph.'); return }
    popup.document.write(`<!doctype html><html><head><title>Dependency graph - ${escape(query)}</title><style>
      @page { size: landscape; margin: 12mm }
      body { font-family: Inter, Arial, sans-serif; color: #111827; margin: 0 }
      h1 { font-size: 18px; margin: 0 0 4px }
      p { margin: 0 0 8px; font-size: 12px; color: #4b5563 }
      .legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 11px; margin-bottom: 10px }
      .legend i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 5px }
      img { max-width: 100%; height: auto; display: block }
    </style></head><body>
      <h1>Dependency graph: &ldquo;${escape(query)}&rdquo;</h1>
      <p>${escape(repoName || 'Repository')} &middot; ${filteredGraph.nodes.length} nodes &middot; ${filteredGraph.edges.length} relationships &middot; ${targets} matches &middot; ${new Date().toLocaleString()}</p>
      <div class="legend">${legend}</div>
      <img src="${image}" onload="setTimeout(function(){window.focus();window.print()},150)" />
    </body></html>`)
    popup.document.close()
  }

  const downloadFilteredGraph = () => {
    const image = filterExport.current?.()
    if (!image) { setFilterError('Nothing to download yet. Run a filter first.'); return }
    const slug = (query || 'graph').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'graph'
    const link = document.createElement('a')
    link.href = image
    link.download = `dependency-graph-${slug}.png`
    document.body.appendChild(link)
    link.click()
    link.remove()
  }

  const explainNode = (node: GraphNode) => {
    const kind = node.type === 'class' ? 'class' : 'function'
    const where = node.path ? ` in \`${node.path}\`` : ''
    setTab('agent')
    void sendMessage(`Explain the ${kind} \`${node.label || node.name || node.id}\`${where} in detail: its purpose, parameters, logic, what it calls and what calls it.`)
  }

  const toggleNode = async (node: GraphNode) => {
    if (!repoId || loadingNodes.current.has(node.id)) return
    if (node.type === 'function' || node.type === 'class') { setSelectedSymbol(node); return }
    setSelectedSymbol(null)

    if (node.type !== 'more' && !node.has_children) return

    if (node.type !== 'more' && expanded.has(node.id)) {
      // Collapse: drop every descendant of this node.
      setFullGraph(previous => {
        const doomed = new Set<string>()
        const stack = [node.id]
        while (stack.length) {
          const current = stack.pop()!
          previous.edges.filter(edge => edge.from === current).forEach(edge => {
            if (!doomed.has(edge.to)) { doomed.add(edge.to); stack.push(edge.to) }
          })
        }
        setExpanded(open => { const next = new Set(open); next.delete(node.id); doomed.forEach(id => next.delete(id)); return next })
        return {
          nodes: previous.nodes.filter(item => !doomed.has(item.id)),
          edges: previous.edges.filter(edge => !doomed.has(edge.from) && !doomed.has(edge.to)),
        }
      })
      return
    }

    loadingNodes.current.add(node.id)
    try {
      const parentId = node.type === 'more' ? node.parent_id! : node.id
      const offset = node.type === 'more' ? node.offset ?? 0 : 0
      const data = await requestJson(`/api/repo/graph/children?repo_id=${encodeURIComponent(repoId)}&parent_id=${encodeURIComponent(parentId)}&offset=${offset}`, undefined, GRAPH_TIMEOUT_MS)
      setFullGraph(previous => {
        const base = node.type === 'more'
          ? { nodes: previous.nodes.filter(item => item.id !== node.id), edges: previous.edges.filter(edge => edge.to !== node.id) }
          : previous
        return mergeGraph(base, data.nodes || [], data.edges || [])
      })
      if (node.type !== 'more') setExpanded(open => new Set(open).add(node.id))
    } catch (error) {
      setConnectError(error instanceof Error ? error.message : 'Unable to expand node')
    } finally {
      loadingNodes.current.delete(node.id)
    }
  }

  const toggleRef = useRef(toggleNode)
  toggleRef.current = toggleNode
  const onToggleNode = useCallback((node: GraphNode) => { void toggleRef.current(node) }, [])
  const filteredDisplayNodes = useMemo(
    () => filteredGraph.nodes.map(node => node.type === 'repository' && repoName ? { ...node, label: repoName, path: repoName } : node),
    [filteredGraph.nodes, repoName],
  )
  const displayNodes = useMemo(
    () => fullGraph.nodes.map(node => node.type === 'repository' && repoName ? { ...node, label: repoName, path: repoName } : node),
    [fullGraph.nodes, repoName],
  )

  const runFilter = async (filterQuery = query) => {
    const value = filterQuery.trim()
    if (!value) { setFilterError('Enter a file name or function name.'); return }
    if (!repoId) { setFilterError('Connect a repository first.'); return }
    setQuery(value); setFilterLoading(true); setFilterError(''); setSelectedNode(null); setCycleSummary(null)
    try {
      const data = await requestJson(`/api/graph/filter?repo_id=${encodeURIComponent(repoId)}&query=${encodeURIComponent(value)}`, undefined, GRAPH_TIMEOUT_MS)
      if (data.status === 'no_results' || !data.nodes?.length) {
        setFilteredGraph({ nodes: [], edges: [] }); setFilterError(`No results found for “${value}”.`)
      } else setFilteredGraph({ nodes: data.nodes || [], edges: data.edges || [], targets: data.targets || [] })
    } catch (error) {
      setFilteredGraph({ nodes: [], edges: [] }); setFilterError(error instanceof Error ? error.message : 'Unable to filter dependencies')
    } finally { setFilterLoading(false) }
  }

  const sendMessage = async (override?: string) => {
    const value = (override ?? question).trim(); if (!value || !repoId) return
    setMessages(previous => [...previous, { role: 'user', content: value }]); setQuestion(''); setChatLoading(true
    )
    try {
      const data = await requestJson('/api/agent/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: value, repo_id: repoId, history: messages.slice(-6).map(({ role, content }) => ({ role, content })) }) }, CHAT_TIMEOUT_MS)
      setMessages(previous => [...previous, { role: 'assistant', content: data.answer || data.response || 'No response was returned.', sources: data.sources || data.references || [], steps: data.steps || [], suggestions: data.suggestions || [] }])
    } catch (error) {
      setMessages(previous => [...previous, { role: 'assistant', content: `Unable to answer: ${error instanceof Error ? error.message : 'Agent request failed'}` }])
    } finally { setChatLoading(false) }
  }

  const handleChatKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); sendMessage() }
  }

  const nodeName = (id: string) => {
    const node = filteredGraph.nodes.find(item => item.id === id)
    if (!node) return id
    const label = node.label || node.name || id
    return node.type ? `${label} (${node.type})` : label
  }
  const incoming = useMemo(() => selectedNode ? filteredGraph.edges.filter(edge => edge.to === selectedNode.id).map(edge => nodeName(edge.from)) : [], [selectedNode, filteredGraph])
  const outgoing = useMemo(() => selectedNode ? filteredGraph.edges.filter(edge => edge.from === selectedNode.id).map(edge => nodeName(edge.to)) : [], [selectedNode, filteredGraph])
  const tabs: { id: Tab; label: string; icon: typeof GitFork }[] = [
    { id: 'connect', label: 'Repo Connector', icon: GitFork },
    { id: 'filter', label: 'Dependency Search', icon: Search },
    { id: 'tour', label: 'Guided Tour', icon: Compass },
    { id: 'impact', label: 'Impact Analyzer', icon: Activity },
    { id: 'agent', label: 'AI Agent', icon: Bot },
  ]

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand"><div className="brand-mark"><FolderGit2 size={19} /></div><div><b>CodeAI</b><span>Engineering Intelligence</span></div></div>
        <nav className="tabs" aria-label="Main navigation">{tabs.map(item => { const Icon = item.icon; return <button key={item.id} className={tab === item.id ? 'tab active' : 'tab'} onClick={() => setTab(item.id)}><Icon size={16} />{item.label}</button> })}</nav>
        <button className="theme-button" onClick={() => setDark(value => !value)} aria-label="Toggle theme">{dark ? <Sun size={18} /> : <Moon size={18} />}</button>
      </header>
      <main className="main-content">
        {tab === 'connect' && <section className="page-grid">
          <aside className="connector-card"><div className="eyebrow">Repository source</div><h1>Connect a repository</h1><p className="muted">Clone and analyze a GitHub repository to explore its structure and dependencies.</p>
            <form onSubmit={async event => { event.preventDefault(); if (!repoUrl.trim()) { setConnectError('Please enter a GitHub repository URL.'); return } setConnectLoading(true); setConnectError(''); setConnectStatus('Cloning and analyzing repository… large repositories can take a few minutes'); try { const data = await requestJson('/api/repo/connect', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ github_url: repoUrl.trim(), branch: branch.trim() || null, access_token: token.trim() || null }) }, CONNECT_TIMEOUT_MS); const id = data.repo_id || data.repository_id; setRepoId(id); sessionStorage.setItem('session_repo_id', id); const name = data.repo_name || repoUrl.trim().split('/').pop()?.replace(/\.git$/, '') || 'Repository'; setRepoName(name); setConnectStatus(data.message || 'Repository connected successfully'); await loadFullGraph(id) } catch (error) { setConnectError(error instanceof Error ? error.message : 'Repository connection failed'); setConnectStatus('') } finally { setConnectLoading(false) } }} className="connector-form">
              <label>GitHub repository URL<input value={repoUrl} onChange={event => setRepoUrl(event.target.value)} placeholder="https://github.com/owner/repository" /></label>
              <label>Branch <span>Optional</span><input value={branch} onChange={event => setBranch(event.target.value)} placeholder="main" /></label>
              <label>Access token <span>Optional</span><input type="password" value={token} onChange={event => setToken(event.target.value)} placeholder="For private repositories" /></label>
              <button className="primary-button" disabled={connectLoading}>{connectLoading ? <><LoaderCircle className="spin" size={17} />Connecting…</> : <><GitFork size={17} />Connect Repo</>}</button>
            </form>{connectStatus && <div className="status success"><Check size={16} />{connectStatus}</div>}{connectError && <div className="status error">{connectError}</div>}
          </aside>
          <div className="graph-column">{repoId && <div className="summary-grid"><div className="summary-card"><span>Repository</span><strong>{repoName}</strong></div><div className="summary-card"><span>Files</span><strong>{summary.files}</strong></div><div className="summary-card"><span>Folders</span><strong>{summary.folders}</strong></div></div>}{selectedSymbol && <div className="symbol-bar"><div><strong>{selectedSymbol.label}</strong> <span>{selectedSymbol.type} · {selectedSymbol.path}</span></div><button className="primary-button" onClick={() => explainNode(selectedSymbol)}><Bot size={15} />Explain this {selectedSymbol.type}</button></div>}<div className="graph-card"><div className="card-header"><div><h2>Dependency Graph</h2><p>Click a folder or file to expand it</p></div><Legend />{repoId && <button className="primary-button" onClick={() => { setTourAutoStart(true); setTab('tour') }}><Compass size={15} />Start tour</button>}</div>{fullGraph.nodes.length ? <div className="graph-scroll"><Suspense fallback={<LoadingState />}><DependencyGraph dark={dark} nodes={displayNodes} edges={fullGraph.edges} expandedIds={expanded} onNodeClick={onToggleNode} /></Suspense></div> : <EmptyState icon={<FolderGit2 size={26} />} title="No graph loaded" text="Connect a repository to render its dependency graph." />}</div></div>
        </section>}
        {tab === 'filter' && <section className="filter-page"><div className="filter-card"><div><div className="eyebrow">Relationship analysis</div><h1>Dependency Search</h1></div><div className="filter-bar"><input value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') runFilter() }} placeholder="Enter file name or function name" /><button className="primary-button" onClick={() => runFilter()} disabled={filterLoading}>{filterLoading ? <LoaderCircle className="spin" size={17} /> : <Search size={17} />}Filter</button><button className="secondary-button" onClick={printFilteredGraph} disabled={filterLoading || !filteredGraph.nodes.length} title="Print the filtered graph"><Printer size={17} />Print graph</button><button className="secondary-button" onClick={downloadFilteredGraph} disabled={filterLoading || !filteredGraph.nodes.length} title="Download the filtered graph as a PNG image"><Download size={17} />Download</button><button className="secondary-button" onClick={findCycles} disabled={filterLoading} title="Find circular imports and call loops"><RefreshCw size={17} />Find cycles</button></div>{filterError && <div className="status error">{filterError}</div>}</div>{cycleSummary && <CycleBanner summary={cycleSummary} />}<div className="legend sticky-legend"><Legend /></div><div className="filter-layout"><div className="graph-card graph-card-large">{filterLoading ? <LoadingState /> : <Suspense fallback={<LoadingState />}>{filteredGraph.nodes.length ? <div className="graph-scroll"><DependencyGraph dark={dark} nodes={filteredDisplayNodes} edges={filteredGraph.edges} targets={filteredGraph.targets} exportRef={filterExport} onNodeClick={setSelectedNode} /></div> : <EmptyState icon={<Search size={26} />} title="Search dependencies" text="Enter a file or function name to inspect its relationship path." />}</Suspense>}</div><aside className="details-panel">{selectedNode ? <><h2>Node Details</h2>{(selectedNode.type === 'function' || selectedNode.type === 'class') && <button className="primary-button" onClick={() => explainNode(selectedNode)}><Bot size={15} />Explain this {selectedNode.type}</button>}<dl><dt>Name</dt><dd>{selectedNode.label || selectedNode.name || selectedNode.id}</dd><dt>Type</dt><dd>{selectedNode.type || selectedNode.group || 'Unknown'}</dd><dt>Path</dt><dd>{selectedNode.path || selectedNode.folderPath || selectedNode.title || '—'}</dd>{selectedNode.type !== 'folder' && selectedNode.type !== 'repository' && <><dt>Folder</dt><dd>{(() => { const p = String(selectedNode.folderPath ?? ((selectedNode.path || '').includes('/') ? (selectedNode.path || '').split('/').slice(0, -1).join('/') : '')); return p || 'Repository root' })()}</dd></>}<dt>Dependencies</dt><dd>{outgoing.length ? <ul className="detail-list">{outgoing.map((name, i) => <li key={i}>{name}</li>)}</ul> : 'None'}</dd><dt>Dependents</dt><dd>{incoming.length ? <ul className="detail-list">{incoming.map((name, i) => <li key={i}>{name}</li>)}</ul> : 'None'}</dd></dl></> : <><h2>Node Details</h2><p className="muted">Click a node to inspect its path, dependencies, and dependents.</p></>}</aside></div></section>}
        {tab === 'tour' && <Suspense fallback={<LoadingState />}><TourGuide repoId={repoId} repoName={repoName} dark={dark} autoStart={tourAutoStart} onAutoStarted={() => setTourAutoStart(false)} onConnect={() => setTab('connect')} /></Suspense>}
        {tab === 'impact' && <Suspense fallback={<LoadingState />}><ImpactAnalyzer repoId={repoId} repoName={repoName} dark={dark} onConnect={() => setTab('connect')} /></Suspense>}
        {tab === 'agent' && <section className="chat-page"><div className="chat-header"><div><div className="eyebrow">Repository assistant</div><h1>AI Engineering Agent</h1></div><button className="secondary-button" onClick={() => setMessages([])}>Clear chat</button></div>{!repoId ? <div className="chat-disabled"><Bot size={28} /><h2>Connect a repo first</h2><p className="muted">Connect a repository before asking questions.</p><button className="primary-button" onClick={() => setTab('connect')}>Go to connector</button></div> : <><div className="chat-messages">{messages.length === 0 && <div className="starter-state"><h2>What would you like to investigate?</h2><div className="starter-grid">{['Explain the project structure', 'Where is the main entry point?', 'What are the key dependencies?'].map(starter => <button key={starter} onClick={() => setQuestion(starter)}>{starter}<ChevronRight size={15} /></button>)}</div></div>}{messages.map((message, index) => <ChatBubble key={index} message={message} onSource={name => { setQuery(name); setTab('filter'); runFilter(name) }} onSuggest={index === messages.length - 1 && !chatLoading ? sendMessage : undefined} />)}{chatLoading && <div className="typing"><span /><span /><span /></div>}</div><div className="chat-compose"><textarea value={question} onChange={event => setQuestion(event.target.value)} onKeyDown={handleChatKey} placeholder="Ask about this repository…" /><button className="send-button" onClick={() => sendMessage()} disabled={chatLoading || !question.trim()}><Send size={18} /></button></div></>}</section>}
      </main>
    </div>
  )
}

// Cloning a large repository over the network can take minutes.
const CONNECT_TIMEOUT_MS = 600000

// The agent investigates with several model calls, so chat needs far longer than other requests.
const CHAT_TIMEOUT_MS = 300000

// One chip per file: the same file is often cited for many line ranges.
const uniqueSources = (sources: Source[]) => [...new Map(sources.map(source => [source.path || source.name || '', source])).values()].filter(source => source.path || source.name)

const STEP_LABELS: Record<string, string> = { list_dir: 'Listed folder', read_file: 'Read file', grep: 'Searched code', find_symbol: 'Found definition', call_graph: 'Checked call graph', semantic_search: 'Semantic search', summarize_path: 'Summarized folder', file_dependencies: 'Checked imports', find_files: 'Found files', list_endpoints: 'Listed endpoints' }

function cleanupRepo(id: string) { fetch('/api/repo/cleanup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ repo_id: id }), keepalive: true }).catch(() => undefined) }

function CycleBanner({ summary }: { summary: CycleSummary }) {
  const { imports, calls } = summary.counts
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
  const chain = (example: string[]) => example.map(item => item.split(' (')[0]).join(' → ')
  if (summary.status === 'no_cycles') return <div className="cycle-banner ok"><b>No circular dependencies found.</b> No import loops between files and no call loops between functions.</div>
  return <div className="cycle-banner warn">
    <div><b>{[imports ? plural(imports, 'import cycle') : '', calls ? plural(calls, 'call cycle') : ''].filter(Boolean).join(' · ')}</b> found. Red dashed lines are the edges that form a loop.</div>
    <ul>{summary.cycles.slice(0, 6).map((cycle, index) => <li key={index}><span className={`cycle-kind ${cycle.kind}`}>{cycle.kind === 'imports' ? 'imports' : 'calls'}</span><code>{chain(cycle.example)}</code>{cycle.size > 2 && <em>{cycle.size} members</em>}</li>)}</ul>
    <small>Imports inside functions (lazy) are not counted as cycles. Call cycles come from name-based analysis and can include false positives.{summary.truncated ? ' Showing the first 150 nodes.' : ''}</small>
  </div>
}

function Legend() { const nodes = [['Repository', '#ef4444'], ['Folder', '#14b8a6'], ['File', '#3b82f6'], ['Class', '#ec4899'], ['Function', '#8b5cf6'], ['Target', '#f59e0b']]; const edges = [['contains', '#94a3b8'], ['defines', '#22c55e'], ['imports', '#3b82f6'], ['calls', '#f97316']]; return <div className="legend">{nodes.map(([label, color]) => <span key={label}><i className="legend-node" style={{ background: color }} />{label}</span>)}{edges.map(([label, color]) => <span key={label}><i className="legend-edge" style={{ background: color }} />{label}</span>)}<span><i className="legend-cycle" />cycle</span></div> }
function EmptyState({ icon, title, text }: { icon: React.ReactNode; title: string; text: string }) { return <div className="empty-state"><div>{icon}</div><h2>{title}</h2><p>{text}</p></div> }
function LoadingState() { return <div className="empty-state"><LoaderCircle className="spin" size={28} /><h2>Loading relationships…</h2></div> }
function ChatBubble({ message, onSource, onSuggest }: { message: ChatMessage; onSource: (name: string) => void; onSuggest?: (question: string) => void }) {
  return <div className={`chat-row ${message.role}`}><div className="chat-bubble">{message.role === 'user' ? <p className="user-text">{message.content}</p> : <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]} components={{ code({ className, children, ...props }) { const isBlock = /language-/.test(className || '') || String(children).includes('\n'); return isBlock ? <code className={className} {...props}>{children}</code> : <code className="inline-code" {...props}>{children}</code> }, table({ children }) { return <div className="md-table"><table>{children}</table></div> } }}>{message.content}</ReactMarkdown></div>}{!!message.steps?.length && <details className="agent-steps"><summary>Investigated with {message.steps.length} step{message.steps.length === 1 ? '' : 's'}</summary><ol>{message.steps.map((step, index) => <li key={index}><b>{STEP_LABELS[step.tool] || step.tool}</b><code>{step.input}</code></li>)}</ol></details>}{!!message.sources?.length && <div className="source-chips">{uniqueSources(message.sources).map((source, index) => <button key={index} onClick={() => onSource(source.name || source.path || '')}>{source.name || source.path || 'Source'}</button>)}</div>}{!!message.suggestions?.length && onSuggest && <div className="source-chips suggestion-chips">{message.suggestions.map(text => <button key={text} onClick={() => onSuggest(text)}>{text}</button>)}</div>}</div></div>
}
export default App
