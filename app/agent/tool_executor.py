import logging

from app.agent.tools import (
    search_repository_code,
    read_repository_file,
    list_repository_files
)

logger = logging.getLogger(__name__)


def execute_selected_tools(repository_id: str, plan: dict, question: str = "") -> dict:
    """Execute only the approved tools selected by the planner."""

    output = {}
    selected_tools = plan.get("tools", [])

    if "search" in selected_tools:

        queries = plan.get("search_queries") or [
            " ".join(plan.get("file_paths", []))
        ]

        if not queries or not queries[0].strip():
            queries = ["repository implementation"]

        output["search_results"] = []

        for query in queries[:3]:
            try:
                results = search_repository_code(
                    repository_id=repository_id,
                    question=query,
                    limit=5
                )

                output["search_results"].extend(results)

            except Exception as exc:
                logger.exception("Repository search failed")
                output.setdefault("errors", []).append(
                    f"Search failed: {exc}"
                )

    if "list_files" in selected_tools:

        try:
            output["repository_files"] = (
                list_repository_files(repository_id)[:100]
            )

        except Exception as exc:
            logger.exception("File listing failed")
            output.setdefault("errors", []).append(
                f"File listing failed: {exc}"
            )

    # Exact identifier resolution: find symbols named directly in the question
    # and inspect their definition files. This works for tests, methods, classes,
    # and underscore-prefixed names without depending on semantic search.
    try:
        import re
        from app.intelligence.dependency_engine import analyze_repository

        analysis = analyze_repository(repository_id)
        known_symbols = {
            symbol["name"]: symbol
            for file_result in analysis
            for symbol in file_result.get("symbols", [])
            if symbol.get("name")
        }

        matched_symbols = []
        for symbol_name in sorted(known_symbols, key=len, reverse=True):
            if re.search(
                rf"(?<![A-Za-z0-9_$]){re.escape(symbol_name)}(?![A-Za-z0-9_$])",
                question,
            ):
                matched_symbols.append(known_symbols[symbol_name])

        if matched_symbols:
            output.setdefault("exact_symbol_matches", [])
            output.setdefault("inspected_files", [])

            for symbol in matched_symbols[:5]:
                match = {
                    "symbol_name": symbol["name"],
                    "file_path": symbol["file_path"],
                    "start_line": symbol["start_line"],
                    "end_line": symbol["end_line"],
                    "execution_mode": symbol.get("execution_mode", "unknown"),
                    "symbol_type": symbol.get("type", "unknown"),
                }
                if match not in output["exact_symbol_matches"]:
                    output["exact_symbol_matches"].append(match)

                try:
                    file_data = read_repository_file(
                        repository_id=repository_id,
                        file_path=symbol["file_path"],
                    )
                    inspected = {
                        "file_path": file_data["file_path"],
                        "content": file_data["content"][:5000],
                    }
                    if inspected not in output["inspected_files"]:
                        output["inspected_files"].append(inspected)
                except Exception as exc:
                    output.setdefault("errors", []).append(
                        f"Could not read exact symbol file {symbol['file_path']}: {exc}"
                    )
    except Exception as exc:
        logger.exception("Exact symbol resolution failed")
        output.setdefault("errors", []).append(
            f"Exact symbol resolution failed: {exc}"
        )

    if "read_file" in selected_tools or "search" in selected_tools:

        output.setdefault("inspected_files", [])

        candidate_paths = list(plan.get("file_paths", []))

        import re
        mentioned_paths = re.findall(
            r"(?<![A-Za-z0-9_.-])(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9]+",
            question,
        )
        for mentioned_path in mentioned_paths:
            if mentioned_path not in candidate_paths:
                candidate_paths.append(mentioned_path)

        candidate_paths = [
            path for path in candidate_paths
            if isinstance(path, str)
            and path.strip()
            and path.strip() not in {".", "./", "repository", "repo"}
            and not path.strip().endswith("/")
        ]

        valid_candidate_paths = list(dict.fromkeys(candidate_paths))[:5]

        for file_path in valid_candidate_paths:

            try:
                file_data = read_repository_file(
                    repository_id=repository_id,
                    file_path=file_path
                )

                output["inspected_files"].append({
                    "file_path": file_data["file_path"],
                    "content": file_data["content"][:5000]
                })

            except Exception as exc:
                logger.warning("File inspection failed: %s", exc)
                output.setdefault("errors", []).append(
                    f"Could not read {file_path}: {exc}"
                )

    if "architecture" in selected_tools:

        try:
            from app.analysis.architecture_engine import (
                discover_architecture
            )

            output["architecture"] = discover_architecture(
                repository_id
            )

        except Exception as exc:
            logger.exception("Architecture analysis failed")
            output.setdefault("errors", []).append(
                f"Architecture analysis failed: {exc}"
            )

    if "dependencies" in selected_tools:

        try:
            from app.intelligence.dependency_engine import (
                analyze_repository
            )

            output["dependencies"] = analyze_repository(
                repository_id
            )

        except Exception as exc:
            logger.exception("Dependency analysis failed")
            output.setdefault("errors", []).append(
                f"Dependency analysis failed: {exc}"
            )

    if "function_inventory" in selected_tools:
        try:
            from app.agent.tools import get_repository_function_inventory
            output["function_inventory"] = get_repository_function_inventory(repository_id)
        except Exception as exc:
            logger.exception("Function inventory failed")
            output.setdefault("errors", []).append(f"Function inventory failed: {exc}")

    if "impact" in selected_tools:
        try:
            from app.intelligence.impact_analyzer import analyze_impact
            import re
            match = re.search(r"(?:function|symbol|method|api)\s+[`'\"]?([A-Za-z_$][\w$]*)", question, re.IGNORECASE)
            symbol_name = match.group(1) if match else ""

            if not symbol_name:
                from app.intelligence.dependency_engine import analyze_repository
                known_symbols = {
                    symbol["name"]
                    for file_result in analyze_repository(repository_id)
                    for symbol in file_result.get("symbols", [])
                    if symbol.get("name")
                }
                exact_match = next(
                    (name for name in sorted(known_symbols, key=len, reverse=True)
                     if re.search(rf"(?<![A-Za-z0-9_$]){re.escape(name)}(?![A-Za-z0-9_$])", question)),
                    "",
                )
                symbol_name = exact_match

            output["impact"] = analyze_impact(repository_id, symbol_name) if symbol_name else {
                "status": "target_not_identified",
                "message": "Specify a function or symbol name for impact analysis.",
            }
        except Exception as exc:
            output.setdefault("errors", []).append(f"Impact analysis failed: {exc}")

    if "proposed_change" in selected_tools:
        try:
            from app.intelligence.proposed_change_analyzer import analyze_proposed_change
            output["proposed_change"] = analyze_proposed_change(
                repository_id=repository_id,
                change_description=question,
            )

            target_name = output["proposed_change"].get("target")
            target_locations = output["proposed_change"].get("target_locations", [])
            output.setdefault("inspected_files", [])
            if target_name:
                output.setdefault("exact_symbol_matches", [])
                for location in target_locations:
                    match = {
                        "symbol_name": target_name,
                        "file_path": location["file"],
                        "start_line": location["start_line"],
                        "end_line": location["end_line"],
                        "execution_mode": location["execution_mode"],
                    }
                    if match not in output["exact_symbol_matches"]:
                        output["exact_symbol_matches"].append(match)

                    try:
                        file_data = read_repository_file(
                            repository_id=repository_id,
                            file_path=location["file"],
                        )
                        inspected = {
                            "file_path": file_data["file_path"],
                            "content": file_data["content"][:5000],
                        }
                        if inspected not in output.get("inspected_files", []):
                            output.setdefault("inspected_files", []).append(inspected)
                    except Exception as exc:
                        output.setdefault("errors", []).append(
                            f"Could not read exact symbol file {location['file']}: {exc}"
                        )
        except Exception as exc:
            output.setdefault("errors", []).append(f"Proposed-change analysis failed: {exc}")

    if "history" in selected_tools:
        try:
            from app.intelligence.git_intelligence import extract_git_history
            output["git_history"] = extract_git_history(repository_id, limit=20)
        except Exception as exc:
            output.setdefault("errors", []).append(f"Git history analysis failed: {exc}")

    if "bug" in selected_tools:
        try:
            from app.analysis.bug_investigator import investigate_bug
            output["bug_investigation"] = investigate_bug(repository_id, question)
        except Exception as exc:
            output.setdefault("errors", []).append(f"Bug investigation failed: {exc}")

    return output
