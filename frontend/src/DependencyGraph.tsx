import { useEffect, useRef } from 'react'
import cytoscape from 'cytoscape'
import type { Core, ElementDefinition } from 'cytoscape'
import dagre from 'cytoscape-dagre'

cytoscape.use(dagre)

export type GraphNode = {
  id: string
  label?: string
  name?: string
  group?: string
  type?: string
  title?: string
  path?: string
  folderPath?: string
  isTarget?: boolean
  impact?: 'changed' | 'impacted'
  tour?: 'stop' | 'context'
  has_children?: boolean
  child_count?: number | null
  parent_id?: string
  offset?: number
}

export type GraphEdge = {
  from: string
  to: string
  label?: string
  is_cycle?: boolean
  lazy?: boolean
}

type Props = {
  nodes: GraphNode[]
  edges: GraphEdge[]
  targets?: string[]
  expandedIds?: Set<string>
  dark?: boolean
  /** Scale the whole graph to fit the panel instead of showing it at full size (zoom stays available). */
  fit?: boolean
  /** Tour camera: '' shows the whole graph, a node id flies to that node and highlights it. Leave undefined for no camera control. */
  focusId?: string
  /** Filled with a function that renders the whole graph to a PNG data URL. */
  exportRef?: { current: (() => string | null) | null }
  onNodeClick?: (node: GraphNode) => void
}

const typeFor = (node: GraphNode) => {
  const value = (node.type || node.group || 'function').toLowerCase()
  if (value === 'repository') return 'Repository'
  if (value === 'folder') return 'Folder'
  if (value === 'file') return 'File'
  if (value === 'class') return 'Class'
  if (value === 'more') return 'More'
  return 'Function'
}

export default function DependencyGraph({ nodes, edges, targets = [], expandedIds, dark = false, fit = false, focusId, exportRef, onNodeClick }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const cyRef = useRef<Core | null>(null)
  const scrolledRef = useRef(false)

  useEffect(() => {
    if (!containerRef.current) return

    const targetIds = new Set(targets.length ? targets : nodes.filter(n => n.isTarget).map(n => n.id))
    const edgeMap = new Map<string, { edge: GraphEdge; relations: string[]; cycle: boolean }>()

    edges.forEach(edge => {
      if (edge.from === edge.to) return

      const key = `${edge.from}|||${edge.to}`
      const relation = (edge.label || 'related').toLowerCase()
      if (!edgeMap.has(key)) edgeMap.set(key, { edge, relations: [relation], cycle: Boolean(edge.is_cycle) })
      else {
        const item = edgeMap.get(key)!
        if (!item.relations.includes(relation)) item.relations.push(relation)
        item.cycle = item.cycle || Boolean(edge.is_cycle)
      }
    })

    const elements: ElementDefinition[] = nodes.map(node => {
      const type = typeFor(node)
      const name = node.label || node.name || node.id
      const rawPath = node.path || node.folderPath || node.title || name
      const path = rawPath === name ? '' : String(rawPath).replace(/\n/g, ' · ')
      const baseLine = path ? `${type.toLowerCase()} · ${path}` : type.toLowerCase()
      const hint = type === 'More' ? 'click to load more'
        : node.has_children ? (expandedIds?.has(node.id) ? '▾ click to collapse' : `▸ click to expand${node.child_count ? ` (${node.child_count})` : ''}`) : ''
      const secondLine = fit ? type.toLowerCase() : hint ? `${baseLine}\n${hint}` : baseLine
      // Size each node to its text: widen up to a cap, then wrap and grow taller.
      const longest = Math.max(name.length, ...secondLine.split('\n').map(line => line.length))
      const width = fit ? Math.min(260, Math.max(110, longest * 7 + 28)) : Math.min(420, Math.max(type === 'Repository' ? 220 : 200, longest * 7 + 32))
      const charsPerLine = Math.max(10, Math.floor((width - 28) / 6.6))
      const lines = Math.ceil(name.length / charsPerLine) + secondLine.split('\n').reduce((sum, line) => sum + Math.ceil(line.length / charsPerLine), 0)
      const height = fit ? Math.max(44, lines * 15 + 20) : Math.max(type === 'Repository' ? 70 : 60, lines * 15 + 28)
      return {
        data: {
          id: node.id,
          label: `${name}\n${secondLine}`,
          type,
          target: targetIds.has(node.id),
          impact: node.impact ?? '',
          tour: node.tour ?? '',
          width,
          height,
          textWidth: width - 28,
        },
      }
    })

    edgeMap.forEach(({ edge, relations, cycle }) => {
      const relation = relations.includes('contains') ? 'contains'
        : relations.includes('defines') ? 'defines'
        : relations.includes('imports') ? 'imports'
        : relations.includes('calls') ? 'calls'
        : relations[0]
      elements.push({
        data: {
          id: `${edge.from}-${edge.to}-${relations.join('-')}`,
          source: edge.from,
          target: edge.to,
          relation,
          cycle,
          lazy: Boolean(edge.lazy),
        },
      })
    })

    if (cyRef.current) cyRef.current.destroy()

    const cy = cytoscape({
      container: containerRef.current,
      elements,
      layout: { name: 'dagre', rankDir: 'TB', nodeSep: 60, rankSep: 100, edgeSep: 20, ranker: 'network-simplex', fit: false, padding: 40, animate: false } as any,
      style: ([
        { selector: 'node', style: { 'shape': 'roundrectangle', 'width': 'data(width)', 'height': 'data(height)', 'background-fill': 'linear-gradient', 'background-gradient-direction': 'to-bottom-right', 'background-gradient-stop-colors': '#8b5cf6 #6d44d8', 'border-width': 1.5, 'border-color': '#c4b5fd', 'border-opacity': 0.9, 'underlay-color': '#8b5cf6', 'underlay-opacity': dark ? 0.28 : 0.18, 'underlay-padding': 6, 'underlay-shape': 'roundrectangle', 'label': 'data(label)', 'color': '#ffffff', 'text-wrap': 'wrap', 'text-max-width': 'data(textWidth)', 'text-overflow-wrap': 'anywhere', 'font-family': 'Inter, system-ui, sans-serif', 'font-weight': 600, 'font-size': 11.5, 'line-height': 1.3, 'text-valign': 'center', 'text-halign': 'center', 'text-background-opacity': 0 } },
        { selector: "node[type = 'Repository']", style: { 'background-gradient-stop-colors': '#fb7185 #e11d48', 'border-color': '#fecdd3', 'underlay-color': '#fb7185' } },
        { selector: "node[type = 'Folder']", style: { 'background-gradient-stop-colors': '#2dd4bf #0d9488', 'border-color': '#99f6e4', 'underlay-color': '#2dd4bf' } },
        { selector: "node[type = 'File']", style: { 'background-gradient-stop-colors': '#60a5fa #2563eb', 'border-color': '#bfdbfe', 'underlay-color': '#60a5fa' } },
        { selector: "node[type = 'Class']", style: { 'background-gradient-stop-colors': '#f472b6 #db2777', 'border-color': '#fbcfe8', 'underlay-color': '#f472b6' } },
        { selector: "node[type = 'Function']", style: { 'background-gradient-stop-colors': '#a78bfa #7c3aed', 'border-color': '#ddd6fe', 'underlay-color': '#a78bfa' } },
        { selector: "node[type = 'More']", style: { 'background-gradient-stop-colors': '#94a3b8 #64748b', 'border-color': '#cbd5e1', 'underlay-color': '#94a3b8' } },
        { selector: 'node[?target]', style: { 'background-gradient-stop-colors': '#fbbf24 #f59e0b', 'border-width': 3, 'border-color': '#fde68a', 'underlay-color': '#f59e0b', 'underlay-opacity': 0.38, 'underlay-padding': 9 } },
        { selector: "node[impact = 'impacted']", style: { 'background-gradient-stop-colors': '#fdba74 #ea580c', 'border-color': '#fed7aa', 'border-width': 3 } },
        { selector: "node[impact = 'changed']", style: { 'background-gradient-stop-colors': '#f87171 #dc2626', 'border-color': '#fecaca', 'border-width': 4 } },
        { selector: "node[tour = 'context']", style: { 'opacity': 0.55 } },
        { selector: "node[tour = 'stop']", style: { 'border-width': 3, 'border-color': '#fbbf24' } },
        { selector: 'node.focus', style: { 'border-width': 6, 'border-color': '#f59e0b', 'overlay-color': '#f59e0b', 'overlay-opacity': 0.22, 'overlay-padding': 12, 'z-index': 20 } },
        { selector: "node[type = 'More']", style: { 'border-style': 'dashed' } },
        { selector: 'node:active', style: { 'overlay-opacity': 0 } },
        { selector: 'edge', style: { 'width': 1.8, 'opacity': 0.9, 'curve-style': 'bezier', 'target-arrow-shape': 'triangle', 'arrow-scale': 1.1, 'target-arrow-color': '#94a3b8', 'line-color': '#94a3b8', 'label': 'data(relation)', 'font-family': 'Inter, system-ui, sans-serif', 'font-size': 9.5, 'font-weight': 600, 'color': dark ? '#cbd5e1' : '#475569', 'text-background-color': dark ? '#121728' : '#ffffff', 'text-background-opacity': 0.95, 'text-background-padding': 3, 'text-background-shape': 'roundrectangle', 'text-rotation': 'autorotate' } },
        { selector: "edge[relation = 'contains']", style: { 'line-color': '#94a3b8', 'target-arrow-color': '#94a3b8' } },
        { selector: "edge[relation = 'defines']", style: { 'line-color': '#22c55e', 'target-arrow-color': '#22c55e' } },
        { selector: "edge[relation = 'imports']", style: { 'line-color': '#3b82f6', 'target-arrow-color': '#3b82f6' } },
        { selector: "edge[relation = 'calls']", style: { 'line-color': '#f97316', 'target-arrow-color': '#f97316' } },
        ...(fit ? [{ selector: 'edge', style: { 'label': '' } }] : []),
        { selector: 'edge[?lazy]', style: { 'line-style': 'dotted' } },
        { selector: 'edge[?cycle]', style: { 'line-style': 'dashed', 'line-color': '#ef4444', 'target-arrow-color': '#ef4444', 'width': 2.6, 'z-index': 10 } },
      ] as any),
      userZoomingEnabled: false,
      userPanningEnabled: false,
      boxSelectionEnabled: false,
      autoungrabify: true,
      minZoom: 0.05,
      maxZoom: 2.5,
    })

    cy.on('layoutstop', () => {
      const bbox = cy.elements().boundingBox()
      const container = containerRef.current
      if (!container) return
      if (fit) {
        container.style.width = `${container.parentElement?.clientWidth ?? 900}px`
        container.style.height = '680px'
        cy.resize()
        cy.fit(undefined, 24)
        return
      }
      // Fill the visible area and centre the graph in it; grow (and scroll) only when it is larger.
      const available = container.parentElement?.clientWidth ?? 0
      const width = Math.max(available, Math.ceil(bbox.w + 80))
      const height = Math.max(620, Math.ceil(bbox.h + 80))
      container.style.width = `${width}px`
      container.style.height = `${height}px`
      cy.resize()
      cy.pan({ x: (width - bbox.w) / 2 - bbox.x1, y: 40 - bbox.y1 })

      // Wider than the panel: open on the root (or the matched nodes), not the geometric
      // middle, which in a wide hierarchy can be empty. After that the user scrolls freely.
      const scroller = container.parentElement
      if (scroller && width > available) {
        if (!scrolledRef.current) {
          const focus = cy.nodes("[type = 'Repository']").first()
          const anchor = focus.nonempty() ? focus : cy.nodes("[?target], [impact = 'changed']").first()
          const renderedX = anchor.nonempty() ? anchor.renderedPosition().x : width / 2
          scroller.scrollLeft = Math.max(0, Math.min(width - available, renderedX - available / 2))
          scroller.scrollTop = 0
        }
        scrolledRef.current = true
      } else {
        scrolledRef.current = false
      }
    })

    cy.on('tap', 'node', event => {
      const id = event.target.id()
      const node = nodes.find(item => item.id === id)
      if (node) onNodeClick?.(node)
    })

    cy.layout({ name: 'dagre', rankDir: 'TB', nodeSep: 60, rankSep: 100, edgeSep: 20, ranker: 'network-simplex', fit: false, padding: 40, animate: false } as any).run()
    cyRef.current = cy

    if (exportRef) {
      exportRef.current = () => {
        const box = cy.elements().boundingBox()
        // Keep the longest side under ~6000px so big graphs still render.
        const scale = Math.min(2, 6000 / Math.max(box.w, box.h, 1))
        return cy.png({ full: true, scale, bg: '#ffffff', output: 'base64uri' }) as string
      }
    }

    return () => {
      if (exportRef) exportRef.current = null
      cy.destroy()
    }
  }, [nodes, edges, targets, expandedIds, dark, fit, exportRef, onNodeClick])

  // Tour camera: fly to the focused node (or back out to the whole graph).
  useEffect(() => {
    const cy = cyRef.current
    if (focusId === undefined || !cy || cy.destroyed()) return
    cy.nodes().removeClass('focus')
    if (!focusId) { cy.animate({ fit: { eles: cy.elements(), padding: 24 }, duration: 600, easing: 'ease-in-out-cubic' }); return }
    const node = cy.getElementById(focusId)
    if (node.empty()) return
    node.addClass('focus')
    cy.animate({ center: { eles: node }, zoom: 1.3, duration: 900, easing: 'ease-in-out-cubic' })
  }, [focusId, nodes, edges])

  return <div ref={containerRef} className="h-[620px] min-h-[620px]" />
}
