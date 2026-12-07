import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import { Moon, Sun, GitFork, FolderGit2, Search, Bot, Copy, Check, Send, ChevronRight, LoaderCircle } from 'lucide-react'
import 'highlight.js/styles/github-dark.css'
import type { GraphEdge, GraphNode } from './DependencyGraph'

const DependencyGraph = lazy(() => import('./DependencyGraph'))

type Tab = 'connect' | 'filter' | 'agent'
type ChatMessage = { role: 'user' | 'assistant'; content: string; sources?: Source[] }
type Source = { name?: string; path?: string; type?: string }

const requestJson = async (url: string, options?: RequestInit) => {
  const controller = new AbortController()
  const timeoutId = window.setTimeout(() => controller.abort(), 15000)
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
  const [repoId, setRepoId] = useState(() => localStorage.getItem('repo_id') || '')
  const [repoName, setRepoName] = useState(() => localStorage.getItem('repo_name') || '')
  const [connectLoading, setConnectLoading] = useState(false)
  const [connectStatus, setConnectStatus] = useState('')
  const [connectError, setConnectError] = useState('')
  const [fullGraph, setFullGraph] = useState<{ nodes: GraphNode[]; edges: GraphEdge[] }>({ nodes: [], edges: [] })
  const [summary, setSummary] = useState({ files: 0, dependencies: 0, totalNodes: 0, renderedNodes: 0, renderedEdges: 0, hasMore: false, nextOffset: 0 })
  const [query, setQuery] = useState('')
  const [filterLoading, setFilterLoading] = useState(false)
  const [filterError, setFilterError] = useState('')
  const [filteredGraph, setFilteredGraph] = useState<{ nodes: GraphNode[]; edges: GraphEdge[]; targets?: string[] }>({ nodes: [], edges: [] })
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [question, setQuestion] = useState('')
  const [chatLoading, setChatLoading] = useState(false)

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    localStorage.setItem('repo-theme', dark ? 'dark' : 'light')
  }, [dark])

  useEffect(() => { if (repoId) loadFullGraph(repoId) }, [])

  const loadFullGraph = async (id: string, offset = 0, append = false) => {
    try {
      const graph = await requestJson(`/api/repo/graph?repo_id=${encodeURIComponent(id)}&offset=${offset}&limit=150`)
      setFullGraph(previous => append
        ? {
            nodes: [...new Map([...previous.nodes, ...(graph.nodes || [])].map(node => [node.id, node])).values()],
            edges: [...new Map([...previous.edges, ...(graph.edges || [])].map((edge, index) => [`${edge.from}-${edge.to}-${edge.label}-${index}`, edge])).values()],
          }
        : { nodes: graph.nodes || [], edges: graph.edges || [] })
      setSummary({
        files: graph.number_of_files ?? graph.total_nodes ?? 0,
        dependencies: graph.number_of_dependencies ?? graph.total_edges ?? 0,
        totalNodes: graph.total_nodes ?? 0,
        renderedNodes: append ? (summary.renderedNodes + (graph.rendered_nodes ?? 0)) : (graph.rendered_nodes ?? graph.nodes?.length ?? 0),
        renderedEdges: append ? (summary.renderedEdges + (graph.rendered_edges ?? 0)) : (graph.rendered_edges ?? graph.edges?.length ?? 0),
        hasMore: Boolean(graph.has_more),
        nextOffset: graph.next_offset ?? offset + 150,
      })
    } catch (error) {
      setConnectError(error instanceof Error ? error.message : 'Unable to load dependency graph')
    } 
  }

  const runFilter = async (filterQuery = query) => {
    const value = filterQuery.trim()
    if (!value) { setFilterError('Enter a file name or function name.'); return }
    if (!repoId) { setFilterError('Connect a repository first.'); return }
    setQuery(value); setFilterLoading(true); setFilterError(''); setSelectedNode(null)
    try {
      const data = await requestJson(`/api/graph/filter?repo_id=${encodeURIComponent(repoId)}&query=${encodeURIComponent(value)}`)
      if (data.status === 'no_results' || !data.nodes?.length) {
        setFilteredGraph({ nodes: [], edges: [] }); setFilterError(`No results found for “${value}”.`)
      } else setFilteredGraph({ nodes: data.nodes || [], edges: data.edges || [], targets: data.targets || [] })
    } catch (error) {
      setFilteredGraph({ nodes: [], edges: [] }); setFilterError(error instanceof Error ? error.message : 'Unable to filter dependencies')
    } finally { setFilterLoading(false) }
  }

  const sendMessage = async () => {
    const value = question.trim(); if (!value || !repoId) return
    setMessages(previous => [...previous, { role: 'user', content: value }]); setQuestion(''); setChatLoading(true
    )
    try {
      const data = await requestJson('/api/agent/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: value, repo_id: repoId }) })
      setMessages(previous => [...previous, { role: 'assistant', content: data.answer || data.response || 'No response was returned.', sources: data.sources || data.references || [] }])
    } catch (error) {
      setMessages(previous => [...previous, { role: 'assistant', content: `Unable to answer: ${error instanceof Error ? error.message : 'Agent request failed'}` }])
    } finally { setChatLoading(false) }
  }

  const handleChatKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); sendMessage() }
  }

  const incoming = useMemo(() => selectedNode ? filteredGraph.edges.filter(edge => edge.to === selectedNode.id).map(edge => edge.from) : [], [selectedNode, filteredGraph])
  const outgoing = useMemo(() => selectedNode ? filteredGraph.edges.filter(edge => edge.from === selectedNode.id).map(edge => edge.to) : [], [selectedNode, filteredGraph])
  const tabs: { id: Tab; label: string; icon: typeof GitFork }[] = [
    { id: 'connect', label: 'Repo Connector', icon: GitFork },
    { id: 'filter', label: 'Dependency Search', icon: Search },
    { id: 'agent', label: 'AI Agent', icon: Bot },
  ]

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand"><div className="brand-mark"><FolderGit2 size={19} /></div><div><b>Repo Explorer</b><span>Engineering Intelligence</span></div></div>
        <nav className="tabs" aria-label="Main navigation">{tabs.map(item => { const Icon = item.icon; return <button key={item.id} className={tab === item.id ? 'tab active' : 'tab'} onClick={() => setTab(item.id)}><Icon size={16} />{item.label}</button> })}</nav>
        <button className="theme-button" onClick={() => setDark(value => !value)} aria-label="Toggle theme">{dark ? <Sun size={18} /> : <Moon size={18} />}</button>
      </header>
      <main className="main-content">
        {tab === 'connect' && <section className="page-grid">
          <aside className="connector-card"><div className="eyebrow">Repository source</div><h1>Connect a repository</h1><p className="muted">Clone and analyze a GitHub repository to explore its structure and dependencies.</p>
            <form onSubmit={async event => { event.preventDefault(); if (!repoUrl.trim()) { setConnectError('Please enter a GitHub repository URL.'); return } setConnectLoading(true); setConnectError(''); setConnectStatus('Cloning and analyzing repository…'); try { const data = await requestJson('/api/repo/connect', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ github_url: repoUrl.trim(), branch: branch.trim() || null, access_token: token.trim() || null }) }); const id = data.repo_id || data.repository_id; setRepoId(id); const name = data.repo_name || repoUrl.trim().split('/').pop()?.replace(/\.git$/, '') || 'Repository'; setRepoName(name); localStorage.setItem('repo_id', id); localStorage.setItem('repo_name', name); setConnectStatus(data.message || 'Repository connected successfully'); await loadFullGraph(id) } catch (error) { setConnectError(error instanceof Error ? error.message : 'Repository connection failed'); setConnectStatus('') } finally { setConnectLoading(false) } }} className="connector-form">
              <label>GitHub repository URL<input value={repoUrl} onChange={event => setRepoUrl(event.target.value)} placeholder="https://github.com/owner/repository" /></label>
              <label>Branch <span>Optional</span><input value={branch} onChange={event => setBranch(event.target.value)} placeholder="main" /></label>
              <label>Access token <span>Optional</span><input type="password" value={token} onChange={event => setToken(event.target.value)} placeholder="For private repositories" /></label>
              <button className="primary-button" disabled={connectLoading}>{connectLoading ? <><LoaderCircle className="spin" size={17} />Connecting…</> : <><GitFork size={17} />Connect Repo</>}</button>
            </form>{connectStatus && <div className="status success"><Check size={16} />{connectStatus}</div>}{connectError && <div className="status error">{connectError}</div>}
          </aside>
          <div className="graph-column">{repoId && <div className="summary-grid"><div className="summary-card"><span>Repository</span><strong>{repoName}</strong></div><div className="summary-card"><span>Files</span><strong>{summary.files}</strong></div><div className="summary-card"><span>Dependencies</span><strong>{summary.dependencies}</strong></div></div>}<div className="graph-card"><div className="card-header"><div><h2>Dependency Graph</h2><p>{summary.hasMore ? `Showing ${summary.renderedNodes} of ${summary.totalNodes} graph nodes` : 'Static hierarchical repository view'}</p></div><Legend /></div>{fullGraph.nodes.length ? <div className="graph-scroll"><Suspense fallback={<LoadingState />}><DependencyGraph nodes={fullGraph.nodes} edges={fullGraph.edges} /></Suspense></div> : <EmptyState icon={<FolderGit2 size={26} />} title="No graph loaded" text="Connect a repository to render its dependency graph." />}</div>{summary.hasMore && repoId && <div style={{ padding: '12px', borderTop: '1px solid var(--border)', textAlign: 'center' }}><button className="secondary-button" onClick={() => loadFullGraph(repoId, summary.nextOffset, true)}>Load more nodes</button></div>}</div>
        </section>}
        {tab === 'filter' && <section className="filter-page"><div className="filter-card"><div><div className="eyebrow">Relationship analysis</div><h1>Dependency Search</h1></div><div className="filter-bar"><input value={query} onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') runFilter() }} placeholder="Enter file name or function name" /><button className="primary-button" onClick={() => runFilter()} disabled={filterLoading}>{filterLoading ? <LoaderCircle className="spin" size={17} /> : <Search size={17} />}Filter</button></div>{filterError && <div className="status error">{filterError}</div>}</div><div className="legend sticky-legend"><Legend /></div><div className="filter-layout"><div className="graph-card graph-card-large">{filterLoading ? <LoadingState /> : <Suspense fallback={<LoadingState />}>{filteredGraph.nodes.length ? <div className="graph-scroll"><DependencyGraph nodes={filteredGraph.nodes} edges={filteredGraph.edges} targets={filteredGraph.targets} onNodeClick={setSelectedNode} /></div> : <EmptyState icon={<Search size={26} />} title="Search dependencies" text="Enter a file or function name to inspect its relationship path." />}</Suspense>}</div><aside className="details-panel">{selectedNode ? <><h2>Node Details</h2><dl><dt>Name</dt><dd>{selectedNode.label || selectedNode.name || selectedNode.id}</dd><dt>Type</dt><dd>{selectedNode.type || selectedNode.group || 'Unknown'}</dd><dt>Path</dt><dd>{selectedNode.path || selectedNode.folderPath || selectedNode.title || '—'}</dd><dt>Dependencies</dt><dd>{outgoing.length ? outgoing.join(', ') : 'None'}</dd><dt>Dependents</dt><dd>{incoming.length ? incoming.join(', ') : 'None'}</dd></dl></> : <><h2>Node Details</h2><p className="muted">Click a node to inspect its path, dependencies, and dependents.</p></>}</aside></div></section>}
        {tab === 'agent' && <section className="chat-page"><div className="chat-header"><div><div className="eyebrow">Repository assistant</div><h1>AI Engineering Agent</h1></div><button className="secondary-button" onClick={() => setMessages([])}>Clear chat</button></div>{!repoId ? <div className="chat-disabled"><Bot size={28} /><h2>Connect a repo first</h2><p className="muted">Connect a repository before asking questions.</p><button className="primary-button" onClick={() => setTab('connect')}>Go to connector</button></div> : <><div className="chat-messages">{messages.length === 0 && <div className="starter-state"><h2>What would you like to investigate?</h2><div className="starter-grid">{['Explain the project structure', 'Where is the main entry point?', 'What are the key dependencies?'].map(starter => <button key={starter} onClick={() => setQuestion(starter)}>{starter}<ChevronRight size={15} /></button>)}</div></div>}{messages.map((message, index) => <ChatBubble key={index} message={message} onSource={name => { setQuery(name); setTab('filter'); runFilter(name) }} />)}{chatLoading && <div className="typing"><span /><span /><span /></div>}</div><div className="chat-compose"><textarea value={question} onChange={event => setQuestion(event.target.value)} onKeyDown={handleChatKey} placeholder="Ask about this repository…" /><button className="send-button" onClick={sendMessage} disabled={chatLoading || !question.trim()}><Send size={18} /></button></div></>}</section>}
      </main>
    </div>
  )
}

function Legend() { const nodes = [['Repository', '#ef4444'], ['Folder', '#14b8a6'], ['File', '#3b82f6'], ['Class', '#ec4899'], ['Function', '#8b5cf6'], ['Target', '#f59e0b']]; const edges = [['contains', '#94a3b8'], ['defines', '#22c55e'], ['imports', '#3b82f6'], ['calls', '#f97316']]; return <div className="legend">{nodes.map(([label, color]) => <span key={label}><i className="legend-node" style={{ background: color }} />{label}</span>)}{edges.map(([label, color]) => <span key={label}><i className="legend-edge" style={{ background: color }} />{label}</span>)}<span><i className="legend-cycle" />cycle</span></div> }
function EmptyState({ icon, title, text }: { icon: React.ReactNode; title: string; text: string }) { return <div className="empty-state"><div>{icon}</div><h2>{title}</h2><p>{text}</p></div> }
function LoadingState() { return <div className="empty-state"><LoaderCircle className="spin" size={28} /><h2>Loading relationships…</h2></div> }
function ChatBubble({ message, onSource }: { message: ChatMessage; onSource: (name: string) => void }) { const [copied, setCopied] = useState(false); return <div className={`chat-row ${message.role}`}><div className="chat-bubble"><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]} components={{ code({ className, children, ...props }) { const text = String(children).replace(/\n$/, ''); return <div className="code-block"><button onClick={async () => { await navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1200) }}>{copied ? <Check size={14} /> : <Copy size={14} />}Copy</button><code className={className} {...props}>{children}</code></div> } }}>{message.content}</ReactMarkdown>{!!message.sources?.length && <div className="source-chips">{message.sources.map((source, index) => <button key={index} onClick={() => onSource(source.name || source.path || '')}>{source.name || source.path || 'Source'}</button>)}</div>}</div></div> }
export default App
