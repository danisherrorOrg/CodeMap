"""
output/html_map.py
------------------
Generates an interactive, self-contained HTML visualization of the call graph
using Cytoscape.js and a hierarchical layout.
Pure read-only/static generation. Never writes files directly to target codebase.
"""

from __future__ import annotations

import json
import re
from typing import Any
from analysis.call_graph import CallGraphResult


def _safe_id(name: str) -> str:
    """Convert a name to a safe HTML/JS identifier."""
    return re.sub(r"[^a-zA-Z0-9_]", "_", name)


def generate_interactive_html(
    call_result: CallGraphResult,
    title: str = "CodeMap Call Graph",
) -> str:
    """
    Generate the contents of a self-contained interactive HTML call graph.
    Uses Cytoscape.js, dagre layout, and Tailwind CSS.
    """
    nodes_data = []
    edges_data = []
    seen_nodes = set()

    # Add the root node first
    root = call_result.root
    root_id = _safe_id(root)
    nodes_data.append({
        "data": {
            "id": root_id,
            "label": root.split(".")[-1] if "." in root else root,
            "fullName": root,
            "isRoot": True,
            "isTruncated": False,
            "filePath": "",
        }
    })
    seen_nodes.add(root)

    # Add other nodes
    for node in call_result.nodes:
        name = node.qualified_name
        node_id = _safe_id(name)
        if name not in seen_nodes:
            seen_nodes.add(name)
            nodes_data.append({
                "data": {
                    "id": node_id,
                    "label": name.split(".")[-1] if "." in name else name,
                    "fullName": name,
                    "isRoot": False,
                    "isTruncated": node.truncated,
                    "filePath": node.file_path,
                }
            })

    # Add edges
    drawn_edges = set()
    for edge in call_result.edges:
        caller = edge.caller
        callee = edge.callee
        if caller not in seen_nodes or callee not in seen_nodes:
            continue

        caller_id = _safe_id(caller)
        callee_id = _safe_id(callee)
        label = edge.condition or ""

        edge_key = (caller_id, callee_id, label)
        if edge_key not in drawn_edges:
            drawn_edges.add(edge_key)
            edges_data.append({
                "data": {
                    "source": caller_id,
                    "target": callee_id,
                    "label": label,
                    "isDynamic": edge.is_dynamic,
                }
            })

    # Prepare elements JSON
    elements = {"nodes": nodes_data, "edges": edges_data}
    elements_json = json.dumps(elements, indent=2)

    # Self-contained HTML Template
    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <!-- Tailwind CSS CDN -->
    <script src="https://cdn.tailwindcss.com"></script>
    <!-- Cytoscape CDN -->
    <script src="https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.26.0/cytoscape.min.js"></script>
    <!-- Dagre & Cytoscape-Dagre CDN -->
    <script src="https://cdnjs.cloudflare.com/ajax/libs/dagre/0.8.5/dagre.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/cytoscape-dagre@2.5.0/cytoscape-dagre.min.js"></script>
    <style>
        body {{
            font-family: 'Inter', system-ui, -apple-system, sans-serif;
            background-color: #0f172a;
            color: #e2e8f0;
        }}
        #cy {{
            width: 100%;
            height: 100%;
            display: block;
        }}
    </style>
</head>
<body class="h-screen overflow-hidden flex flex-col">
    <!-- Header -->
    <header class="bg-slate-900 border-b border-slate-800 p-4 flex justify-between items-center z-10">
        <div>
            <h1 class="text-xl font-bold tracking-tight text-white flex items-center gap-2">
                🕸️ {title}
            </h1>
            <p class="text-xs text-slate-400 mt-1">Interactive Call Graph Map — Click nodes for code details</p>
        </div>
        <div class="flex gap-2">
            <input type="text" id="search" placeholder="Search symbol..." 
                   class="bg-slate-800 border border-slate-700 text-sm rounded-lg px-3 py-1.5 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 w-64">
            <button onclick="resetView()" class="bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold px-3 py-1.5 rounded-lg transition-colors">
                Fit Graph
            </button>
        </div>
    </header>

    <!-- Main Workspace -->
    <div class="flex-1 flex overflow-hidden">
        <!-- Sidebar Details -->
        <aside class="w-80 bg-slate-900 border-r border-slate-800 p-6 flex flex-col justify-between overflow-y-auto z-10">
            <div id="details-content">
                <h2 class="text-lg font-semibold text-white border-b border-slate-800 pb-3 mb-4">Node Context</h2>
                <div class="text-sm text-slate-400 italic">Click any node in the diagram to inspect its parameters, location, and connections.</div>
            </div>
            <div class="text-[10px] text-slate-500 border-t border-slate-800 pt-4 mt-6">
                CodeMap MCP • Static Analysis Tool
            </div>
        </aside>

        <!-- Cytoscape Canvas Container -->
        <main class="flex-1 relative bg-slate-950">
            <div id="cy"></div>
        </main>
    </div>

    <script>
        document.addEventListener('DOMContentLoaded', function() {{
            const elements = {elements_json};

            // Register cytoscape-dagre layout extension
            if (typeof cytoscapeDagre !== 'undefined') {{
                cytoscape.use(cytoscapeDagre);
            }}

            const cy = window.cy = cytoscape({{
                container: document.getElementById('cy'),
                elements: elements,
                style: [
                    {{
                        selector: 'node',
                        style: {{
                            'label': 'data(label)',
                            'background-color': '#4f46e5',
                            'color': '#ffffff',
                            'font-family': 'Inter, sans-serif',
                            'font-size': '11px',
                            'font-weight': 'bold',
                            'text-valign': 'center',
                            'text-halign': 'center',
                            'width': '110px',
                            'height': '35px',
                            'shape': 'round-rectangle',
                            'border-width': '2px',
                            'border-color': '#818cf8',
                            'overlay-padding': '4px'
                        }}
                    }},
                    {{
                        selector: 'node[?isRoot]',
                        style: {{
                            'background-color': '#10b981',
                            'border-color': '#34d399',
                            'width': '130px',
                            'height': '40px'
                        }}
                    }},
                    {{
                        selector: 'node[?isTruncated]',
                        style: {{
                            'border-style': 'dashed',
                            'background-color': '#ec4899',
                            'border-color': '#f472b6'
                        }}
                    }},
                    {{
                        selector: 'edge',
                        style: {{
                            'width': 2,
                            'line-color': '#475569',
                            'target-arrow-color': '#475569',
                            'target-arrow-shape': 'triangle',
                            'curve-style': 'bezier',
                            'font-size': '9px',
                            'color': '#94a3b8',
                            'text-margin-y': -8,
                            'edge-text-rotation': 'autorotate'
                        }}
                    }},
                    {{
                        selector: 'edge[label][label != ""]',
                        style: {{
                            'label': 'data(label)'
                        }}
                    }},
                    {{
                        selector: 'edge[?isDynamic]',
                        style: {{
                            'line-color': '#eab308',
                            'target-arrow-color': '#eab308',
                            'line-style': 'dashed'
                        }}
                    }},
                    {{
                        selector: 'node.highlight',
                        style: {{
                            'background-color': '#f59e0b',
                            'border-color': '#fbbf24',
                            'scale': 1.15
                        }}
                    }},
                    {{
                        selector: 'node.dimmed',
                        style: {{
                            'opacity': 0.25
                        }}
                    }},
                    {{
                        selector: 'edge.dimmed',
                        style: {{
                            'opacity': 0.1
                        }}
                    }}
                ],
                layout: {{
                    name: 'dagre',
                    nodeSep: 60,
                    edgeSep: 40,
                    rankSep: 80,
                    rankDir: 'TB'
                }}
            }});

            // Interactive details on node click
            cy.on('tap', 'node', function(evt) {{
                const node = evt.target;
                const data = node.data();
                
                // Dim other nodes
                cy.elements().removeClass('highlight dimmed');
                const connectedEdges = node.connectedEdges();
                const neighbors = node.neighborhood().nodes();
                
                cy.elements().addClass('dimmed');
                node.removeClass('dimmed');
                neighbors.removeClass('dimmed');
                connectedEdges.removeClass('dimmed');

                // Get caller / callee lists
                const callers = connectedEdges.filter(e => e.target().id() === node.id()).sources().map(n => n.data('fullName'));
                const callees = connectedEdges.filter(e => e.source().id() === node.id()).targets().map(n => n.data('fullName'));

                // Populate Sidebar HTML
                let detailsHtml = `
                    <h2 class="text-lg font-semibold text-white border-b border-slate-800 pb-3 mb-4 flex items-center gap-2">
                        <span>🔍</span> Node Details
                    </h2>
                    <div class="space-y-4">
                        <div>
                            <span class="text-xs font-semibold text-slate-500 uppercase tracking-wider block">Symbol Name</span>
                            <span class="text-sm font-mono text-indigo-400 break-words">${{data.fullName}}</span>
                        </div>
                        ${{data.filePath ? `
                        <div>
                            <span class="text-xs font-semibold text-slate-500 uppercase tracking-wider block">File Location</span>
                            <span class="text-xs font-mono text-slate-300 break-all">${{data.filePath}}</span>
                        </div>` : ''}}
                        <div>
                            <span class="text-xs font-semibold text-slate-500 uppercase tracking-wider block">Role</span>
                            <span class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${{data.isRoot ? 'bg-emerald-900 text-emerald-300' : (data.isTruncated ? 'bg-pink-900 text-pink-300' : 'bg-blue-900 text-blue-300')}}">
                                ${{data.isRoot ? 'Root Target' : (data.isTruncated ? 'Truncated Branch' : 'Helper Symbol')}}
                            </span>
                        </div>
                        <div>
                            <span class="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1">Inbound Callers (${{callers.length}})</span>
                            ${{callers.length > 0 ? `<ul class="list-disc pl-4 text-xs space-y-1 font-mono text-slate-400">${{callers.map(c => `<li>${{c}}</li>`).join('')}}</ul>` : '<span class="text-xs text-slate-500">None</span>'}}
                        </div>
                        <div>
                            <span class="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1">Outbound Callees (${{callees.length}})</span>
                            ${{callees.length > 0 ? `<ul class="list-disc pl-4 text-xs space-y-1 font-mono text-slate-400">${{callees.map(c => `<li>${{c}}</li>`).join('')}}</ul>` : '<span class="text-xs text-slate-500">None</span>'}}
                        </div>
                    </div>
                `;
                document.getElementById('details-content').innerHTML = detailsHtml;
            }});

            // Click canvas to clear highlight
            cy.on('tap', function(evt) {{
                if (evt.target === cy) {{
                    cy.elements().removeClass('highlight dimmed');
                    document.getElementById('details-content').innerHTML = `
                        <h2 class="text-lg font-semibold text-white border-b border-slate-800 pb-3 mb-4">Node Context</h2>
                        <div class="text-sm text-slate-400 italic">Click any node in the diagram to inspect its parameters, location, and connections.</div>
                    `;
                }}
            }});

            // Search functionality
            document.getElementById('search').addEventListener('input', function(e) {{
                const val = e.target.value.toLowerCase();
                cy.elements().removeClass('highlight dimmed');
                if (!val) return;

                const match = cy.nodes().filter(n => n.data('fullName').toLowerCase().includes(val));
                if (match.length > 0) {{
                    match.addClass('highlight');
                    cy.nodes().difference(match).addClass('dimmed');
                    cy.edges().addClass('dimmed');
                }}
            }});
        }});

        function resetView() {{
            if (window.cy) {{
                window.cy.fit();
                window.cy.center();
            }}
        }}
    </script>
</body>
</html>
"""
    return html_content
