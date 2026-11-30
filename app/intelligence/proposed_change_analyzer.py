import re
from pathlib import Path

from app.intelligence.dependency_engine import analyze_repository


def analyze_proposed_change(repository_id: str, symbol_name: str = "", change_description: str = ""):
    """Analyze likely repository impact for a proposed symbol or API change."""
    analysis = analyze_repository(repository_id)

    target = symbol_name.strip()

    all_symbols = []
    for file_result in analysis:
        all_symbols.extend(file_result.get("symbols", []))

    file_hint_match = re.search(r"(?:\"path\"\s*:\s*\"|(?:^|\s))([^\s\"{}]+\.(?:py|js|jsx|ts|tsx|java|go|rs|php|rb|c|cpp|h|hpp))", change_description)
    file_hint = file_hint_match.group(1).strip() if file_hint_match else ""

    if file_hint:
        normalized_hint = file_hint.replace("\\", "/")
        repository_paths = sorted({symbol["file_path"] for symbol in all_symbols if symbol.get("file_path")})

        if normalized_hint not in repository_paths:
            suffix_matches = [
                path for path in repository_paths
                if path.endswith("/" + normalized_hint) or path == normalized_hint
            ]
            if len(suffix_matches) == 1:
                file_hint = suffix_matches[0]
            else:
                basename_matches = [
                    path for path in repository_paths
                    if Path(path).name == Path(normalized_hint).name
                ]
                if len(basename_matches) == 1:
                    file_hint = basename_matches[0]

    if not target:
        known_names = sorted({symbol["name"] for symbol in all_symbols if symbol.get("name")}, key=len, reverse=True)
        for known_name in known_names:
            if re.search(rf"(?<![A-Za-z0-9_$]){re.escape(known_name)}(?![A-Za-z0-9_$])", change_description):
                target = known_name
                break

    if not target:
        patterns = (
            r"(?:function|method|symbol|api)\s+[`'\"]?([A-Za-z_$][\w$]*)",
            r"(?:change|modify|make|convert|rename|replace)\s+(?:the\s+)?(?:function\s+)?([A-Za-z_$][\w$]*)",
            r"(?:what happens?|what will|effect).*?\b([A-Za-z_$][\w$]*)\b",
        )
        target = ""
        for pattern in patterns:
            match = re.search(pattern, change_description, re.IGNORECASE)
            if match:
                target = match.group(1)
                break

    description = change_description.lower()
    if re.search(r"\bdowngrade\b", description):
        proposed_mode = "downgrade"
    elif re.search(r"\b(async|await|promise)\b", description):
        proposed_mode = "async"
    elif re.search(r"\bsync\b", description):
        proposed_mode = "sync"
    else:
        proposed_mode = "unknown"

    direct_dependents = []
    target_symbols = []
    all_symbols = []

    for file_result in analysis:
        for symbol in file_result.get("symbols", []):
            all_symbols.append(symbol)
            if target and symbol["name"] == target:
                target_symbols.append(symbol)

    for file_result in analysis:
        for call in file_result.get("calls", []):
            if call["target_name"] == target:
                source = next(
                    (symbol for symbol in all_symbols if symbol["id"] == call["source_id"]),
                    None,
                )
                direct_dependents.append({
                    "dependent_symbol": source["name"] if source else "unknown",
                    "dependent_file": call["file_path"],
                    "dependent_language": source.get("language") if source else file_result.get("language", "unknown"),
                    "call_type": call.get("call_type", "call"),
                    "call_execution_mode": call.get("execution_mode", "unknown"),
                    "dependency_depth": 1,
                })

    unique = {}
    for item in direct_dependents:
        unique[(item["dependent_file"], item["dependent_symbol"], item["call_type"])] = item

    direct = list(unique.values())

    breaking_changes = []
    compatibility_risks = []
    for target_symbol in target_symbols:
        current_mode = target_symbol.get("execution_mode", "unknown")
        if proposed_mode != "unknown" and proposed_mode != current_mode:
            breaking_changes.append({
                "symbol": target_symbol["name"],
                "file": target_symbol["file_path"],
                "change": f"execution mode changes from {current_mode} to {proposed_mode}",
            })
            if proposed_mode == "async":
                compatibility_risks.append("Synchronous callers may need await, Promise handling, or callback adaptation.")
            elif proposed_mode == "sync":
                compatibility_risks.append("Existing async callers may need to remove await or adapt to a direct return value.")

    affected_files = sorted({item["dependent_file"] for item in direct})

    return {
        "target": target or None,
        "file_hint": file_hint or None,
        "target_locations": [
            {
                "file": item["file_path"],
                "start_line": item["start_line"],
                "end_line": item["end_line"],
                "execution_mode": item.get("execution_mode", "unknown"),
            }
            for item in target_symbols
        ],
        "proposed_execution_mode": proposed_mode,
        "target_symbols": target_symbols,
        "direct_dependents": direct,
        "total_direct_dependents": len(direct),
        "affected_files": affected_files,
        "total_affected_files": len(affected_files),
        "breaking_changes": breaking_changes,
        "compatibility_risks": compatibility_risks,
        "change_description": change_description,
        "status": "static_cross_language_analysis",
        "message": "Impact was derived from extracted source symbols and call relationships.",
    }
