import re
import uuid
from pathlib import Path


LANGUAGE_BY_SUFFIX = {
    ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".java": "java", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp",
    ".go": "go", ".rs": "rust", ".php": "php", ".rb": "ruby",
}


def _symbol_id(file_path, name, line):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{file_path}:{name}:{line}"))


def analyze_cross_language_file(file_path, content):
    suffix = Path(file_path).suffix.lower()
    language = LANGUAGE_BY_SUFFIX.get(suffix)
    if not language:
        return {"file_path": file_path, "language": language, "symbols": [], "calls": [], "imports": []}

    lines = content.splitlines()
    symbols = []
    calls = []
    imports = []

    patterns = {
        "javascript": re.compile(r"(?P<async>\basync\s+)?(?:function\s*(?:\*\s*)?(?P<name>[A-Za-z_$][\w$]*)|(?:const|let|var)\s+(?P<arrow>[A-Za-z_$][\w$]*)\s*=\s*(?P<arrow_async>async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)"),
        "typescript": re.compile(r"(?P<async>\basync\s+)?(?:function\s*(?:\*\s*)?(?P<name>[A-Za-z_$][\w$]*)|(?:const|let|var)\s+(?P<arrow>[A-Za-z_$][\w$]*)\s*=\s*(?P<arrow_async>async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)"),
        "java": re.compile(r"(?:^|;|})\s*(?:(?:public|protected|private|static|final|synchronized|native|abstract|default)\s+)*(?:<[A-Za-z?,\s]+>\s*)?[A-Za-z_$][\w<>?,\[\]. ]*\s+(?P<name>[A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*(?:throws\s+[^{]+)?\{"),
        "cpp": re.compile(r"(?P<name>[A-Za-z_$][\w:]*)\s*\([^;{}]*\)\s*(?:const\s*)?(?:->\s*[^{]+)?\{"),
        "c": re.compile(r"(?P<name>[A-Za-z_$][\w:]*)\s*\([^;{}]*\)\s*\{"),
        "go": re.compile(r"^\s*func\s*(?:\([^)]*\)\s*)?(?P<name>[A-Za-z_$][\w$]*)\s*\("),
        "rust": re.compile(r"^\s*(?P<async>pub\s*)?(?P<async2>async\s*)?(?:unsafe\s*)?fn\s+(?P<name>[A-Za-z_$][\w$]*)"),
        "php": re.compile(r"(?:public|protected|private)?\s*(?P<async>async\s+)?function\s*(?P<name>[A-Za-z_$][\w$]*)\s*\("),
        "ruby": re.compile(r"^\s*def\s+(?P<name>[A-Za-z_$][\w$]*(?:[.][A-Za-z_$][\w$]*)?|[A-Za-z_$][\w$]*)"),
    }

    pattern = patterns[language]
    for index, line in enumerate(lines, 1):
        match = pattern.search(line)
        if not match:
            continue

        name = match.groupdict().get("name") or match.groupdict().get("arrow")
        if not name:
            continue

        mode = "async" if (match.groupdict().get("async") or match.groupdict().get("arrow_async") or match.groupdict().get("async2")) else "sync"
        if language == "javascript" and re.search(r"\bPromise\b|\.then\s*\(|\.catch\s*\(", line):
            mode = "promise"

        symbol_id = _symbol_id(file_path, name, index)
        symbols.append({
            "id": symbol_id,
            "name": name,
            "qualified_name": f"{file_path}:{name}",
            "type": "function",
            "kind": "method" if language == "java" else "function",
            "execution_mode": mode,
            "language": language,
            "file_path": file_path,
            "start_line": index,
            "end_line": index,
            "signature": line.strip(),
        })

        for call_match in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*(?:\.\w+\s*)?\(", line):
            target = call_match.group(1)
            if target not in {name, "if", "for", "while", "switch", "catch", "return", "await", "require", "include", "new"}:
                calls.append({
                    "source_id": symbol_id,
                    "target_name": target,
                    "file_path": file_path,
                    "execution_mode": "async" if re.search(r"\bawait\b", line) else "sync",
                })

    import_patterns = (
        r"(?:from\s+['\"]([^'\"]+)['\"]|require\s*\(['\"]([^'\"]+)['\"]\)|import\s+(?:[\w.]+\s+from\s+)?['\"]([^'\"]+)['\"])",
        r"^\s*(?:import|use)\s+([A-Za-z_][\w./]*)",
    )
    for line in lines:
        for pattern in import_patterns:
            for match in re.finditer(pattern, line):
                module = next((value for value in match.groups() if value), None)
                if module:
                    imports.append({"module": module, "file_path": file_path})

    return {"file_path": file_path, "language": language, "symbols": symbols, "calls": calls, "imports": imports}
