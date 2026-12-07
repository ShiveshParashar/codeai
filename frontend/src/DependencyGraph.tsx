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
}

export type GraphEdge = {
  from: string
  to: string
  label?: string
  is_cycle?: boolean
}

type Props = {
  nodes: GraphNode[]
  edges: GraphEdge[]
  targets?: string[]
  onNodeClick?: (node: GraphNode) => void
}

const typeFor = (node: GraphNode) => {
  const value = (node.type || node.group || 'function').toLowerCase()
  if (value === 'repository') return 'Repository'
  if (value === 'folder') return 'Folder'
  if (value === 'file') return 'File'
  if (value === 'class') return 'Class'
  return 'Function'
}

export default function DependencyGraph({ nodes, edges, targets = [], onNodeClick }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const cyRef = useRef<Core | null>(null)

  useEffect(() => {
    if (!containerRef.current) return

    const targetIds = new Set(targets.length ? targets : nodes.filter(n => n.isTarget).map(n => n.id))
    const edgeMap = new Map<string, { edge: GraphEdge; relations: string[] }>()

    edges.forEach(edge => {
      if (edge.from === edge.to) return

      const key = `${edge.from}|||${edge.to}`
      const relation = (edge.label || 'related').toLowerCase()
      if (!edgeMap.has(key)) edgeMap.set(key, { edge, relations: [relation] })
      else {
        const item = edgeMap.get(key)!
        if (!item.relations.includes(relation)) item.relations.push(relation)
      }
    })

    const elements: ElementDefinition[] = nodes.map(node => {
      const type = typeFor(node)
      const name = node.label || node.name || node.id
      const rawPath = node.path || node.folderPath || node.title || name
      const path = rawPath === name ? '' : String(rawPath).replace(/\n/g, ' · ')
      const secondLine = path ? `${type.toLowerCase()} · ${path}` : type.toLowerCase()
      return {
        data: {
          id: node.id,
          label: `${name}\n${secondLine}`,
          type,
          target: targetIds.has(node.id),
          width: type === 'Repository' ? 220 : 200,
          height: type === 'Repository' ? 70 : 60,
        },
      }
    })

    edgeMap.forEach(({ edge, relations }) => {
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
          cycle: Boolean(edge.is_cycle),
        },
      })
    })

    if (cyRef.current) cyRef.current.destroy()

    const cy = cytoscape({
      container: containerRef.current,
      elements,
      layout: { name: 'dagre', rankDir: 'TB', nodeSep: 60, rankSep: 100, edgeSep: 20, ranker: 'network-simplex', fit: false, padding: 40, animate: false } as any,
      style: ([
        { selector: 'node', style: { 'shape': 'roundrectangle', 'width': 'data(width)', 'height': 'data(height)', 'background-color': '#8b5cf6', 'border-width': 2, 'border-color': '#c4b5fd', 'label': 'data(label)', 'color': '#fff', 'text-wrap': 'wrap', 'text-max-width': 180, 'font-size': 11, 'text-valign': 'center', 'text-halign': 'center', 'text-background-opacity': 0 } },
        { selector: "node[type = 'Repository']", style: { 'background-color': '#ef4444', 'border-color': '#fecaca' } },
        { selector: "node[type = 'Folder']", style: { 'background-color': '#14b8a6', 'border-color': '#99f6e4' } },
        { selector: "node[type = 'File']", style: { 'background-color': '#3b82f6', 'border-color': '#93c5fd' } },
        { selector: "node[type = 'Class']", style: { 'background-color': '#ec4899', 'border-color': '#f9a8d4' } },
        { selector: "node[type = 'Function']", style: { 'background-color': '#8b5cf6', 'border-color': '#c4b5fd' } },
        { selector: 'node[target]', style: { 'background-color': '#f59e0b', 'border-width': 4, 'border-color': '#facc15' } },
        { selector: 'edge', style: { 'width': 2, 'curve-style': 'bezier', 'target-arrow-shape': 'triangle', 'target-arrow-color': '#94a3b8', 'line-color': '#94a3b8', 'label': 'data(relation)', 'font-size': 10, 'color': '#e5e7eb', 'text-background-color': '#111827', 'text-background-opacity': 1, 'text-background-padding': 3, 'text-rotation': 'autorotate' } },
        { selector: "edge[relation = 'contains']", style: { 'line-color': '#94a3b8', 'target-arrow-color': '#94a3b8' } },
        { selector: "edge[relation = 'defines']", style: { 'line-color': '#22c55e', 'target-arrow-color': '#22c55e' } },
        { selector: "edge[relation = 'imports']", style: { 'line-color': '#3b82f6', 'target-arrow-color': '#3b82f6' } },
        { selector: "edge[relation = 'calls']", style: { 'line-color': '#f97316', 'target-arrow-color': '#f97316' } },
        { selector: 'edge[cycle]', style: { 'line-style': 'dashed', 'line-color': '#ef4444', 'target-arrow-color': '#ef4444' } },
      ] as any),
      userZoomingEnabled: false,
      userPanningEnabled: false,
      boxSelectionEnabled: false,
      autoungrabify: true,
    })

    cy.on('layoutstop', () => {
      const bbox = cy.elements().boundingBox()
      if (containerRef.current) {
        containerRef.current.style.width = `${Math.max(800, Math.ceil(bbox.w + 80))}px`
        containerRef.current.style.height = `${Math.max(620, Math.ceil(bbox.h + 80))}px`
      }
      cy.resize()
      cy.pan({ x: 40, y: 40 })
    })

    cy.on('tap', 'node', event => {
      const id = event.target.id()
      const node = nodes.find(item => item.id === id)
      if (node) onNodeClick?.(node)
    })

    cy.layout({ name: 'dagre', rankDir: 'TB', nodeSep: 60, rankSep: 100, edgeSep: 20, ranker: 'network-simplex', fit: false, padding: 40, animate: false } as any).run()
    cyRef.current = cy

    return () => cy.destroy()
  }, [nodes, edges, targets, onNodeClick])

  return <div ref={containerRef} className="h-[620px] min-h-[620px]" />
}
