"""Store a connected repository's graph in Neo4j (when Neo4j is configured).

Runs in the background after /api/repo/connect. The app never depends on it:
without Neo4j, or if syncing fails, the graph is built from the cloned files.
"""

import threading

from app.graph import neo4j_service

_status: dict[str, dict] = {}
_lock = threading.Lock()


def _set(repository_id, **values):
    with _lock:
        _status.setdefault(repository_id, {}).update(values)


def get_status(repository_id):
    configured = neo4j_service.is_configured()
    connected = neo4j_service.verify_connection() if configured else False

    with _lock:
        state = dict(_status.get(repository_id, {}))

    if not configured:
        state.setdefault("state", "disabled")
    elif not connected:
        state["state"] = "unreachable"
    elif "state" not in state:
        # No record: the server restarted (or the sync never started). Check
        # what Neo4j already holds, and start a sync if it holds nothing.
        counts = neo4j_service.graph_counts(repository_id)
        if counts and counts.get("files"):
            state.update(state="ready", **counts)
            _set(repository_id, **state)
        else:
            _start_background_sync(repository_id)
            state["state"] = "running"

    state.update(configured=configured, connected=connected)
    return state


def _start_background_sync(repository_id):
    with _lock:
        if _status.get(repository_id, {}).get("state") == "running":
            return
        _status.setdefault(repository_id, {})["state"] = "running"
    threading.Thread(
        target=sync_repository_graph, args=(repository_id,), daemon=True
    ).start()


def sync_repository_graph(repository_id):
    """Analyse the repository and write folders, files, symbols, calls and imports."""
    if not neo4j_service.is_configured():
        _set(repository_id, state="disabled")
        return False
    if not neo4j_service.verify_connection():
        _set(repository_id, state="unreachable")
        return False

    _set(repository_id, state="running")
    try:
        from pathlib import Path

        from app.dashboard.dependency_graph_service import invalidate_graph_cache
        from app.intelligence.dependency_engine import (
            analyze_repository,
            store_dependency_graph,
        )
        from app.services.import_graph import build_import_edges
        from app.services.repository_service import get_repository_path

        neo4j_service.create_constraints()
        analysis = analyze_repository(repository_id)
        summary = store_dependency_graph(repository_id, analysis)
        if summary.get("status") != "success":
            _set(repository_id, state="failed", error=summary.get("message", ""))
            return False

        file_ids = {
            item["file_path"].replace("\\", "/"): f"file:{repository_id}:{item['file_path'].replace(chr(92), '/')}"
            for item in analysis
        }
        root = Path(get_repository_path(repository_id)).resolve()
        imports = neo4j_service.store_import_edges(
            repository_id, build_import_edges(root, file_ids)
        )

        invalidate_graph_cache(repository_id)
        _set(
            repository_id,
            state="ready",
            files=summary.get("total_files", 0),
            symbols=summary.get("total_symbols", 0),
            imports=imports,
            error="",
        )
        return True
    except Exception as exc:  # repo deleted mid-sync, DB hiccup, ...
        print("Neo4j sync failed:", exc)
        _set(repository_id, state="failed", error=str(exc)[:200])
        return False


def forget(repository_id):
    """Drop the stored graph and local status for a removed repository."""
    with _lock:
        _status.pop(repository_id, None)
    return neo4j_service.delete_repository_graph(repository_id)
