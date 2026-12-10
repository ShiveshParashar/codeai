import time
from pathlib import Path, PurePosixPath

from app.graph.neo4j_service import driver, verify_connection
from app.services.repository_service import get_repository_path

_graph_cache = {}
_GRAPH_CACHE_TTL_SECONDS = 1800
MAX_FILTER_MATCHES = 150
MAX_IMPORT_NEIGHBOURS = 40

_GROUP_ORDER = {
    "Repository": 0,
    "Folder": 1,
    "File": 2,
    "Symbol": 3,
}

IGNORED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".idea",
    ".vscode",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    ".next",
}


def invalidate_graph_cache(repository_id=None):
    if repository_id is None:
        _graph_cache.clear()
    else:
        _graph_cache.pop(repository_id, None)


def should_ignore(path):
    return any(
        part in IGNORED_DIRECTORIES
        for part in path.parts
    )


# ---------------------------------------------------------
# PUBLIC API
# ---------------------------------------------------------

def get_dependency_graph(
    repository_id,
    offset=0,
    limit=150,
    search=None,
):
    get_repository_path(repository_id)

    graph = _load_full_graph(repository_id)

    if search and search.strip():
        graph = filter_dependency_graph_with_ancestors(
            graph,
            search.strip(),
        )

    return paginate_dependency_graph(
        graph,
        offset,
        limit,
    )


def filter_repository_graph(repository_id, query):
    """Full (unpaginated) filtered graph for the Dependency Search tab."""
    get_repository_path(repository_id)

    graph = filter_dependency_graph_with_ancestors(
        _load_full_graph(repository_id),
        query.strip(),
    )

    graph["status"] = "ok" if graph["matched_nodes"] else "no_results"
    graph["total_matches"] = graph["matched_nodes"]

    if not graph["matched_nodes"]:
        graph["nodes"] = []
        graph["edges"] = []

    return graph


def filter_dependency_graph_with_ancestors(graph, query):
    """
    Filters matching nodes while preserving parent/ancestor hierarchy
    (Repository -> Folder -> File -> Symbol) and connected CALLS edges
    so filtered views remain connected and complete.
    """
    needle = query.lower()
    all_nodes = graph.get("nodes", [])
    all_edges = graph.get("edges", [])

    nodes_by_id = {str(n["id"]): n for n in all_nodes}
    repo_id = graph.get("repository_id")

    # Build reverse parent map from CONTAINS and DEFINES edges
    parent_map = {}
    for edge in all_edges:
        if edge.get("label") in ("CONTAINS", "DEFINES"):
            src = str(edge["from"])
            dst = str(edge["to"])
            parent_map.setdefault(dst, set()).add(src)

    matched_ids = {
        str(node["id"])
        for node in all_nodes
        if needle in str(node.get("label", "")).lower()
    }

    # Keep result graphs renderable on huge repositories.
    truncated = len(matched_ids) > MAX_FILTER_MATCHES
    if truncated:
        matched_ids = set(sorted(matched_ids)[:MAX_FILTER_MATCHES])

    # Symbols defined by a matched file, so a file search shows its contents.
    child_map = {}
    for edge in all_edges:
        if edge.get("label") in ("CONTAINS", "DEFINES"):
            child_map.setdefault(
                str(edge["from"]), set()
            ).add(str(edge["to"]))

    included_ids = set(matched_ids)

    # Files that import / are imported by a matched file.
    import_neighbours = 0
    for edge in all_edges:
        if edge.get("label") != "IMPORTS" or import_neighbours >= MAX_IMPORT_NEIGHBOURS:
            continue
        src, dst = str(edge["from"]), str(edge["to"])
        if src in matched_ids or dst in matched_ids:
            included_ids.update((src, dst))
            import_neighbours += 1

    for matched_id in matched_ids:
        node = nodes_by_id.get(matched_id, {})
        if node.get("group") == "File":
            included_ids.update(child_map.get(matched_id, ()))

    stack = list(included_ids)

    while stack:
        current_id = stack.pop()
        for parent_id in parent_map.get(current_id, ()):
            if parent_id not in included_ids:
                included_ids.add(parent_id)
                stack.append(parent_id)

    if repo_id and str(repo_id) in nodes_by_id:
        included_ids.add(str(repo_id))

    # Include direct CALLS neighbors of matched symbols
    for edge in all_edges:
        if edge.get("label") == "CALLS":
            src = str(edge["from"])
            dst = str(edge["to"])
            if src in matched_ids or dst in matched_ids:
                included_ids.add(src)
                included_ids.add(dst)
                for endpoint in (src, dst):
                    p_stack = [endpoint]
                    while p_stack:
                        cur = p_stack.pop()
                        for p_id in parent_map.get(cur, ()):
                            if p_id not in included_ids:
                                included_ids.add(p_id)
                                p_stack.append(p_id)

    filtered_nodes = _order_nodes([
        {**node, "isTarget": str(node["id"]) in matched_ids}
        for node in all_nodes
        if str(node["id"]) in included_ids
    ])

    filtered_edges = [
        edge for edge in all_edges
        if str(edge["from"]) in included_ids
        and str(edge["to"]) in included_ids
    ]

    return {
        **graph,
        "total_nodes": len(filtered_nodes),
        "total_edges": len(filtered_edges),
        "matched_nodes": len(matched_ids),
        "truncated": truncated,
        "targets": sorted(matched_ids),
        "nodes": filtered_nodes,
        "edges": filtered_edges,
    }


def get_graph_children(
    repository_id,
    parent_id=None,
):
    """
    Returns direct children of a Repository, Folder or File.
    Supports lazy folder expansion.
    """
    get_repository_path(repository_id)

    graph = _load_full_graph(repository_id)

    parent_id = parent_id or repository_id

    child_edges = [
        edge
        for edge in graph["edges"]
        if edge["from"] == parent_id
        and edge["label"] in ("CONTAINS", "DEFINES")
    ]

    child_ids = {
        edge["to"]
        for edge in child_edges
    }

    nodes = [
        node
        for node in graph["nodes"]
        if node["id"] in child_ids
    ]

    parent = [
        node
        for node in graph["nodes"]
        if node["id"] == parent_id
    ]

    calls = [
        edge
        for edge in graph["edges"]
        if edge["label"] == "CALLS"
        and edge["from"] in child_ids
        and edge["to"] in child_ids
    ]

    return {
        "parent_id": parent_id,
        "nodes": parent + nodes,
        "edges": child_edges + calls,
        "total_children": len(nodes),
    }


# ---------------------------------------------------------
# GRAPH LOADING
# ---------------------------------------------------------

def load_full_graph(repository_id):
    """Public accessor for the cached full graph."""
    return _load_full_graph(repository_id)


def _load_full_graph(repository_id):
    cached = _graph_cache.get(repository_id)

    if (
        cached
        and time.monotonic() - cached["created_at"]
        < _GRAPH_CACHE_TTL_SECONDS
    ):
        return cached["graph"]

    graph = None

    if driver is not None and verify_connection():
        graph = _build_neo4j_graph(repository_id)

    if graph is None:
        graph = build_static_dependency_graph(repository_id)

    graph["nodes"] = _order_nodes(
        _annotate_nodes(graph["nodes"])
    )

    try:
        _enrich_with_imports_and_cycles(graph, repository_id)
    except Exception as exc:  # never let analysis break the graph itself
        print("Import/cycle analysis failed:", exc)
        graph.setdefault("cycles", [])

    _graph_cache[repository_id] = {
        "created_at": time.monotonic(),
        "graph": graph,
    }

    return graph


def _enrich_with_imports_and_cycles(graph, repository_id):
    """Add file-to-file IMPORTS edges and flag every edge that sits on a cycle.

    Import cycles ignore "lazy" imports (inside functions), which do not loop at
    import time. Call cycles come from a name-based call graph, so they are
    approximate and reported separately.
    """
    from app.services.import_graph import (
        build_import_edges,
        example_cycle,
        strongly_connected_components,
    )

    nodes = graph["nodes"]
    edges = graph["edges"]
    def describe(node):
        if node.get("type") in ("file", "folder", "repository"):
            return node.get("path") or node.get("label") or str(node["id"])
        name = node.get("label") or str(node["id"])
        return f"{name} ({node['path']})" if node.get("path") else name

    labels = {str(n["id"]): describe(n) for n in nodes}

    if not any(e["label"] == "IMPORTS" for e in edges):
        file_ids = {n["path"]: n["id"] for n in nodes if n.get("type") == "file" and n.get("path")}
        if file_ids:
            root = Path(get_repository_path(repository_id)).resolve()
            edges.extend(build_import_edges(root, file_ids))

    cycles = []

    def analyse(kind, selected):
        adjacency = {}
        for edge in selected:
            adjacency.setdefault(str(edge["from"]), set()).add(str(edge["to"]))
            adjacency.setdefault(str(edge["to"]), set())

        in_cycle = {}
        for component in strongly_connected_components(adjacency):
            for member in component:
                in_cycle[member] = len(cycles)
            cycles.append({
                "kind": kind,
                "size": len(component),
                "members": sorted(component),
                "labels": sorted(labels.get(m, m) for m in component),
                "example": [labels.get(m, m) for m in example_cycle(component, adjacency)],
            })

        for edge in selected:
            src, dst = str(edge["from"]), str(edge["to"])
            if src in in_cycle and in_cycle.get(dst) == in_cycle[src]:
                edge["is_cycle"] = True

    analyse("imports", [e for e in edges if e["label"] == "IMPORTS" and not e.get("lazy")])
    # The call graph links calls to definitions by name, so dunder methods such as
    # `super().__init__()` match every `__init__` in a file and invent cycles.
    names = {str(n["id"]): str(n.get("label") or "") for n in nodes}

    def is_dunder(node_id):
        name = names.get(str(node_id), "").rsplit(".", 1)[-1]
        return len(name) > 4 and name.startswith("__") and name.endswith("__")

    analyse("calls", [
        e for e in edges
        if e["label"] == "CALLS" and e["from"] != e["to"]
        and not is_dunder(e["from"]) and not is_dunder(e["to"])
    ])

    for edge in edges:
        if edge["label"] == "CALLS" and edge["from"] == edge["to"]:
            edge["is_cycle"] = True
            cycles.append({
                "kind": "recursion", "size": 1, "members": [str(edge["from"])],
                "labels": [labels.get(str(edge["from"]), str(edge["from"]))],
                "example": [labels.get(str(edge["from"]), str(edge["from"]))] * 2,
            })

    order = {"imports": 0, "calls": 1, "recursion": 2}
    cycles.sort(key=lambda c: (order[c["kind"]], -c["size"], c["labels"][0]))
    graph["cycles"] = cycles
    graph["total_edges"] = len(edges)


MAX_CYCLE_VIEW_NODES = 150


def get_cycles_graph(repository_id):
    """Only the nodes and edges that sit on a cycle, plus a readable summary."""
    get_repository_path(repository_id)
    graph = _load_full_graph(repository_id)
    cycles = graph.get("cycles", [])
    # Recursion is a single function calling itself: noise in a graph view.
    shown = [c for c in cycles if c["kind"] != "recursion"]

    members = []
    for cycle in shown:
        for member in cycle["members"]:
            if member not in members and len(members) < MAX_CYCLE_VIEW_NODES:
                members.append(member)
    member_set = set(members)

    nodes = [
        {**n, "isTarget": True}
        for n in graph.get("nodes", []) if str(n["id"]) in member_set
    ]
    edges = [
        e for e in graph.get("edges", [])
        if e.get("is_cycle") and str(e["from"]) in member_set and str(e["to"]) in member_set
    ]

    counts = {kind: sum(1 for c in cycles if c["kind"] == kind) for kind in ("imports", "calls", "recursion")}
    return {
        "repo_id": repository_id,
        "status": "ok" if shown else "no_cycles",
        "nodes": _order_nodes(nodes),
        "edges": edges,
        "targets": sorted(member_set),
        "counts": counts,
        "cycles": [
            {"kind": c["kind"], "size": c["size"], "example": c["example"]}
            for c in shown[:25]
        ],
        "truncated": len(members) >= MAX_CYCLE_VIEW_NODES,
    }


def _annotate_nodes(nodes):
    """Give every node an explicit `type` and `path` so the UI can colour
    Repository / Folder / File / Class / Function consistently."""
    for node in nodes:
        group = node.get("group")

        if group == "Repository":
            node["type"] = "repository"
            node["path"] = node.get("label", "")
        elif group == "Folder":
            node["type"] = "folder"
            node["path"] = node.get("title") or node.get("label", "")
        elif group == "File":
            node["type"] = "file"
            node["path"] = node.get("title") or node.get("label", "")
        else:
            symbol_type = str(
                node.get("symbol_type") or node.get("title") or ""
            ).lower()
            node["type"] = (
                "class" if "class" in symbol_type else "function"
            )
            node.setdefault("path", "")

    return nodes


def _order_nodes(nodes):
    def key(node):
        group = node.get("group")

        depth = (
            str(node.get("title", "")).count("/")
            if group == "Folder"
            else 0
        )

        return (
            _GROUP_ORDER.get(group, 9),
            depth,
            str(node.get("title", "")),
        )

    return sorted(nodes, key=key)


# ---------------------------------------------------------
# NEO4J GRAPH
# ---------------------------------------------------------

def _build_neo4j_graph(repository_id):
    nodes = [{
        "id": repository_id,
        "label": "Repository",
        "group": "Repository",
        "title": f"Repository: {repository_id}",
    }]

    edges = []

    try:
        with driver.session() as session:
            # 1. Folders
            for record in session.run(
                """
                MATCH (:Repository {id: $repo_id})
                      -[:CONTAINS*1..]->(d:Folder)

                RETURN DISTINCT
                    d.id AS id,
                    d.name AS name,
                    d.path AS path
                """,
                repo_id=repository_id,
            ):
                nodes.append({
                    "id": record["id"],
                    "label": record["name"] or "Unknown folder",
                    "group": "Folder",
                    "title": record["path"] or "Unknown folder",
                })

            # 2. Files
            for record in session.run(
                """
                MATCH (:Repository {id: $repo_id})
                      -[:CONTAINS*1..]->(f:File)

                RETURN DISTINCT
                    f.id AS id,
                    f.path AS path,
                    f.name AS name
                """,
                repo_id=repository_id,
            ):
                path = record["path"] or "Unknown file"

                nodes.append({
                    "id": record["id"],
                    "label": record["name"] or path.split("/")[-1],
                    "group": "File",
                    "title": path,
                })

            # 3. Symbols
            for record in session.run(
                """
                MATCH (:Repository {id: $repo_id})
                      -[:CONTAINS*1..]->(f:File)
                      -[:DEFINES]->(s:Symbol)

                RETURN DISTINCT
                    f.path AS file_path,
                    s.id AS id,
                    s.name AS name,
                    s.type AS type,
                    s.start_line AS start_line,
                    s.end_line AS end_line
                """,
                repo_id=repository_id,
            ):
                nodes.append({
                    "id": record["id"],
                    "label": record["name"] or "Unknown symbol",
                    "group": "Symbol",
                    "symbol_type": record["type"],
                    "path": record["file_path"],
                    "title": (
                        f"Type: {record['type']}\n"
                        f"Lines: {record['start_line']}-"
                        f"{record['end_line']}"
                    ),
                })

            # 4. All direct hierarchy relationships
            for record in session.run(
                """
                MATCH (:Repository {id: $repo_id})
                      -[:CONTAINS*0..]->(p)
                      -[:CONTAINS]->(c)

                RETURN DISTINCT
                    p.id AS source,
                    c.id AS target
                """,
                repo_id=repository_id,
            ):
                edges.append({
                    "from": record["source"],
                    "to": record["target"],
                    "label": "CONTAINS",
                })

            # 5. File -> Symbol
            for record in session.run(
                """
                MATCH (:Repository {id: $repo_id})
                      -[:CONTAINS*1..]->(f:File)
                      -[:DEFINES]->(s:Symbol)

                RETURN DISTINCT
                    f.id AS source,
                    s.id AS target
                """,
                repo_id=repository_id,
            ):
                edges.append({
                    "from": record["source"],
                    "to": record["target"],
                    "label": "DEFINES",
                })

            # 6. Symbol -> Symbol
            for record in session.run(
                """
                MATCH (r:Repository {id: $repo_id})
                      -[:CONTAINS*1..]->(:File)
                      -[:DEFINES]->(source:Symbol)

                MATCH (r)-[:CONTAINS*1..]->(:File)
                      -[:DEFINES]->(target:Symbol)

                MATCH (source)-[:CALLS]->(target)

                RETURN DISTINCT
                    source.id AS source,
                    target.id AS target
                """,
                repo_id=repository_id,
            ):
                edges.append({
                    "from": record["source"],
                    "to": record["target"],
                    "label": "CALLS",
                })

            # 7. File -> File imports (stored by the Neo4j sync)
            for record in session.run(
                """
                MATCH (a:File {repository_id: $repo_id})
                      -[r:IMPORTS]->(b:File {repository_id: $repo_id})
                RETURN a.id AS source, b.id AS target, r.lazy AS lazy
                """,
                repo_id=repository_id,
            ):
                edges.append({
                    "from": record["source"],
                    "to": record["target"],
                    "label": "IMPORTS",
                    "lazy": bool(record["lazy"]),
                })

    except Exception as exc:
        print("Neo4j graph loading failed:", exc)
        return None

    if len(nodes) <= 1:
        return None

    return {
        "repository_id": repository_id,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "nodes": nodes,
        "edges": edges,
        "status": "neo4j",
        "message": "Repository graph loaded from Neo4j.",
    }


# ---------------------------------------------------------
# STATIC REPOSITORY STRUCTURE
# ---------------------------------------------------------

def add_folder_chain(
    repository_id,
    relative_path,
    nodes_by_id,
    add_edge,
):
    parts = PurePosixPath(
        relative_path.replace("\\", "/")
    ).parts

    parent_id = repository_id

    for index in range(len(parts) - 1):
        folder_path = "/".join(
            parts[:index + 1]
        )

        folder_id = (
            f"folder:{repository_id}:{folder_path}"
        )

        if folder_id not in nodes_by_id:
            nodes_by_id[folder_id] = {
                "id": folder_id,
                "label": parts[index],
                "group": "Folder",
                "title": folder_path,
            }

        add_edge(
            parent_id,
            folder_id,
            "CONTAINS",
        )

        parent_id = folder_id

    return parent_id


def build_static_dependency_graph(repository_id):
    from app.intelligence.dependency_engine import (
        analyze_repository,
    )

    root = Path(
        get_repository_path(repository_id)
    ).resolve()

    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(
            f"Repository not found: {root}"
        )

    nodes_by_id = {
        repository_id: {
            "id": repository_id,
            "label": root.name,
            "group": "Repository",
            "title": f"Repository: {root.name}",
        }
    }

    edges = []
    edges_by_key = set()

    def add_edge(source, target, label):
        key = (source, target, label)
        if key not in edges_by_key:
            edges_by_key.add(key)
            edges.append({
                "from": source,
                "to": target,
                "label": label,
            })

    # 1. Scan ALL directories independently.
    directories = sorted(
        [
            path
            for path in root.rglob("*")
            if path.is_dir()
            and not should_ignore(
                path.relative_to(root)
            )
        ],
        key=lambda path: (
            len(path.relative_to(root).parts),
            path.as_posix(),
        ),
    )

    for directory in directories:
        relative = directory.relative_to(
            root
        ).as_posix()

        add_folder_chain(
            repository_id,
            relative + "/placeholder",
            nodes_by_id,
            add_edge,
        )

    # 2. Scan ALL files, regardless of extension.
    for file_path in root.rglob("*"):
        if not file_path.is_file():
            continue

        relative = file_path.relative_to(root)

        if should_ignore(relative):
            continue

        relative_path = relative.as_posix()

        file_id = (
            f"file:{repository_id}:{relative_path}"
        )

        nodes_by_id[file_id] = {
            "id": file_id,
            "label": file_path.name,
            "group": "File",
            "title": relative_path,
        }

        parent_id = repository_id

        if len(relative.parts) > 1:
            parent_path = "/".join(
                relative.parts[:-1]
            )

            parent_id = (
                f"folder:{repository_id}:{parent_path}"
            )

        add_edge(
            parent_id,
            file_id,
            "CONTAINS",
        )

    # 3. Analyze source code separately.
    analysis = analyze_repository(repository_id)

    all_symbols = []

    for file_result in analysis:
        relative_path = (
            file_result["file_path"].replace("\\", "/")
        )

        file_id = (
            f"file:{repository_id}:{relative_path}"
        )

        for symbol in file_result.get("symbols", []):
            all_symbols.append(symbol)

            symbol_id = (
                f"{repository_id}:{symbol['id']}"
            )

            nodes_by_id[symbol_id] = {
                "id": symbol_id,
                "label": symbol["name"],
                "group": "Symbol",
                "symbol_type": symbol.get("type", "unknown"),
                "path": relative_path,
                "title": (
                    f"{symbol['name']}\n"
                    f"Type: {symbol.get('type', 'unknown')}\n"
                    f"File: {relative_path}\n"
                    f"Lines: {symbol.get('start_line', 0)}-"
                    f"{symbol.get('end_line', 0)}"
                ),
            }

            add_edge(
                file_id,
                symbol_id,
                "DEFINES",
            )

    # 4. Resolve CALLS relationships.
    symbol_lookup = {}

    for symbol in all_symbols:
        symbol_lookup.setdefault(
            symbol["name"], []
        ).append(symbol)

    for file_result in analysis:
        imported_modules = {
            item["module"]
            for item in file_result.get("imports", [])
        }

        for call in file_result.get("calls", []):
            candidates = symbol_lookup.get(
                call["target_name"], []
            )

            for candidate in candidates:
                same_file = (
                    candidate["file_path"]
                    == call["file_path"]
                )

                candidate_module = (
                    candidate["file_path"]
                    .replace("/", ".")
                    .removesuffix(".py")
                )

                imported_candidate = any(
                    candidate_module == module
                    or candidate_module.endswith(
                        f".{module}"
                    )
                    or module.endswith(
                        f".{candidate_module.rsplit('.', 1)[-1]}"
                    )
                    for module in imported_modules
                )

                if same_file or imported_candidate:
                    add_edge(
                        f"{repository_id}:{call['source_id']}",
                        f"{repository_id}:{candidate['id']}",
                        "CALLS",
                    )

    nodes = list(nodes_by_id.values())

    return {
        "repository_id": repository_id,
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "nodes": nodes,
        "edges": edges,
        "status": "static_repository_scan",
        "message": "Complete repository structure generated.",
    }


# ---------------------------------------------------------
# PAGINATION
# ---------------------------------------------------------

def paginate_dependency_graph(
    graph,
    offset,
    limit,
):
    offset = max(0, offset)
    limit = min(500, max(1, limit))

    all_nodes = graph.get("nodes", [])
    all_edges = graph.get("edges", [])

    page_nodes = all_nodes[
        offset:offset + limit
    ]

    kept_ids = {
        str(node["id"])
        for node in page_nodes
    }

    rendered_edges = [
        edge
        for edge in all_edges
        if str(edge["from"]) in kept_ids
        and str(edge["to"]) in kept_ids
    ][:1200]

    return {
        **graph,
        "offset": offset,
        "limit": limit,
        "has_more": offset + limit < len(all_nodes),
        "next_offset": offset + limit,
        "rendered_nodes": len(page_nodes),
        "rendered_edges": len(rendered_edges),
        "nodes": page_nodes,
        "edges": rendered_edges,
    }

# ---------------------------------------------------------
# LAZY (ON-DEMAND) GRAPH FOR LARGE REPOSITORIES
# ---------------------------------------------------------
# Only the direct children of one node are computed per request, straight
# from disk, so cost is proportional to what the user opens, not repo size.

LAZY_PAGE_SIZE = 200
LAZY_MAX_FILE_BYTES = 1_000_000


def _code_suffixes():
    from app.services.chunking_service import GENERIC_EXTENSIONS
    from app.services.language_chunkers import SUFFIX_TO_LANGUAGE

    return {".py"} | set(GENERIC_EXTENSIONS) | set(SUFFIX_TO_LANGUAGE)


def _visible_entries(directory: Path):
    try:
        entries = [
            entry for entry in directory.iterdir()
            if entry.name not in IGNORED_DIRECTORIES
        ]
    except OSError:
        return []

    # Folders first, then files, each alphabetical.
    return sorted(entries, key=lambda e: (not e.is_dir(), e.name.lower()))


def _lazy_node(repository_id, root, entry, code_suffixes):
    relative = entry.relative_to(root).as_posix()

    if entry.is_dir():
        return {
            "id": f"folder:{repository_id}:{relative}",
            "label": entry.name,
            "group": "Folder",
            "type": "folder",
            "title": relative,
            "path": relative,
            "has_children": True,
            "child_count": len(_visible_entries(entry)),
        }

    return {
        "id": f"file:{repository_id}:{relative}",
        "label": entry.name,
        "group": "File",
        "type": "file",
        "title": relative,
        "path": relative,
        "has_children": entry.suffix.lower() in code_suffixes,
        "child_count": None,
    }


def _file_symbols(path: Path, relative: str):
    """(name, type, start_line, end_line) for the code symbols in one file."""
    suffix = path.suffix.lower()

    try:
        if path.stat().st_size > LAZY_MAX_FILE_BYTES:
            return []
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    from app.services.chunking_service import GENERIC_EXTENSIONS
    from app.services.language_chunkers import (
        block_end,
        extract_symbols,
        language_for_suffix,
    )

    if suffix == ".py":
        from app.services.code_parser import parse_python_file

        return [
            (s["name"], "class" if s["type"] == "class" else "function",
             s["start_line"], s["end_line"])
            for s in parse_python_file(relative, content)
        ]

    if suffix in GENERIC_EXTENSIONS:
        from app.intelligence.cross_language_analyzer import analyze_cross_language_file

        lines = content.splitlines()
        return [
            (s["name"], "function", s["start_line"],
             block_end(lines, s["start_line"], s.get("language")))
            for s in analyze_cross_language_file(relative, content).get("symbols", [])
        ]

    language = language_for_suffix(relative)
    if language:
        return [
            (s["name"], s["type"], s["start_line"], s["end_line"])
            for s in extract_symbols(relative, content, language)
        ]

    return []


def get_lazy_graph_children(repository_id, parent_id=None, offset=0, limit=LAZY_PAGE_SIZE):
    """Direct children of the repository root, a folder, or a file.

    Returns nodes/edges to merge into the client graph, plus a "+N more"
    node when the parent has more children than one page.
    """
    root = Path(get_repository_path(repository_id)).resolve()
    offset = max(0, offset)
    limit = min(500, max(1, limit))
    parent_id = parent_id or repository_id

    nodes = []
    edges = []
    code_suffixes = _code_suffixes()

    if parent_id == repository_id:
        children = [
            _lazy_node(repository_id, root, e, code_suffixes)
            for e in _visible_entries(root)
        ]
        label = "CONTAINS"
        nodes.append({
            "id": repository_id,
            "label": root.name,
            "group": "Repository",
            "type": "repository",
            "title": f"Repository: {root.name}",
            "path": root.name,
            "has_children": bool(children),
            "child_count": len(children),
        }) if offset == 0 else None
    else:
        kind, _, rest = parent_id.partition(":")
        _, _, relative = rest.partition(":")
        target = (root / relative).resolve()

        if kind not in {"folder", "file"} or (target != root and root not in target.parents):
            raise ValueError("Unknown graph node")

        if kind == "folder" and target.is_dir():
            children = [
                _lazy_node(repository_id, root, e, code_suffixes)
                for e in _visible_entries(target)
            ]
            label = "CONTAINS"
        elif kind == "file" and target.is_file():
            children = [
                {
                    "id": f"symbol:{repository_id}:{relative}:{name}:{start}",
                    "label": name,
                    "group": "Symbol",
                    "type": symbol_type,
                    "title": f"{symbol_type}\n{relative}:{start}-{end}",
                    "path": relative,
                    "has_children": False,
                    "child_count": None,
                }
                for name, symbol_type, start, end in _file_symbols(target, relative)
            ]
            label = "DEFINES"
        else:
            raise ValueError("Graph node not found")

    total = len(children)
    page = children[offset:offset + limit]
    nodes.extend(page)
    edges.extend({"from": parent_id, "to": c["id"], "label": label} for c in page)

    next_offset = offset + limit
    has_more = next_offset < total

    if has_more:
        more_id = f"more:{parent_id}:{next_offset}"
        nodes.append({
            "id": more_id,
            "label": f"+{total - next_offset} more",
            "group": "More",
            "type": "more",
            "title": "Click to load more",
            "path": "",
            "has_children": False,
            "child_count": None,
            "parent_id": parent_id,
            "offset": next_offset,
        })
        edges.append({"from": parent_id, "to": more_id, "label": label})

    return {
        "parent_id": parent_id,
        "nodes": nodes,
        "edges": edges,
        "total_children": total,
        "has_more": has_more,
        "next_offset": next_offset,
    }
