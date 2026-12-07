import re
from pathlib import PurePosixPath

MAX_BLOCK_LINES = 300
_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "return", "else", "using",
    "lock", "foreach", "when", "guard", "do", "try", "new", "await",
}

_MODIFIERS = (
    r"(?:(?:public|private|protected|internal|fileprivate|open|override|final|"
    r"static|abstract|virtual|sealed|partial|async|suspend|inline|data|enum|"
    r"lazy|implicit|case|external|unsafe|const|mutating|convenience|required)\s+)*"
)

# language -> list of (regex with named group `name`, symbol type)
LANGUAGE_PATTERNS = {
    "kotlin": [
        (re.compile(rf"^\s*{_MODIFIERS}fun\s+(?:<[^>]+>\s*)?(?:[\w.]+\.)?(?P<name>\w+)\s*\("), "function"),
        (re.compile(rf"^\s*{_MODIFIERS}(?:class|object|interface)\s+(?P<name>\w+)"), "class"),
    ],
    "swift": [
        (re.compile(rf"^\s*{_MODIFIERS}func\s+(?P<name>[\w]+)"), "function"),
        (re.compile(rf"^\s*{_MODIFIERS}(?:class|struct|enum|protocol|extension|actor)\s+(?P<name>\w+)"), "class"),
    ],
    "csharp": [
        (re.compile(rf"^\s*{_MODIFIERS}(?:class|struct|interface|enum|record)\s+(?P<name>\w+)"), "class"),
        (re.compile(rf"^\s*(?:(?:public|private|protected|internal|static|virtual|override|async|abstract|sealed|extern|unsafe|new)\s+)+[\w<>\[\],.?]+\s+(?P<name>\w+)\s*(?:<[^>]+>)?\s*\([^;]*$"), "function"),
    ],
    "dart": [
        (re.compile(r"^\s*(?:abstract\s+)?(?:class|mixin|enum|extension)\s+(?P<name>\w+)"), "class"),
        (re.compile(r"^\s*(?:static\s+)?(?:[\w<>?,\[\]]+\s+)(?P<name>\w+)\s*\([^;]*\)\s*(?:async\s*\*?\s*)?(?:\{|=>)"), "function"),
    ],
    "scala": [
        (re.compile(rf"^\s*{_MODIFIERS}def\s+(?P<name>\w+)"), "function"),
        (re.compile(rf"^\s*{_MODIFIERS}(?:class|object|trait)\s+(?P<name>\w+)"), "class"),
    ],
    "shell": [
        (re.compile(r"^\s*function\s+(?P<name>[\w-]+)"), "function"),
        (re.compile(r"^\s*(?P<name>[A-Za-z_][\w-]*)\s*\(\)\s*\{?"), "function"),
    ],
}

SUFFIX_TO_LANGUAGE = {
    ".kt": "kotlin", ".kts": "kotlin", ".swift": "swift", ".cs": "csharp",
    ".dart": "dart", ".scala": "scala", ".sh": "shell", ".bash": "shell",
}


def language_for_suffix(file_path: str) -> str | None:
    return SUFFIX_TO_LANGUAGE.get(PurePosixPath(file_path).suffix.lower())


def block_end(lines: list[str], start: int, language: str | None = None) -> int:
    """1-based end line of the block that starts at 1-based line ``start``.

    Brace languages: matching '}'. Ruby: the matching 'end' at the same
    indent. Otherwise (expression-bodied definitions): the declaration line.
    """
    index = start - 1
    limit = min(len(lines), index + MAX_BLOCK_LINES)

    if language == "ruby":
        indent = len(lines[index]) - len(lines[index].lstrip())
        for i in range(index + 1, limit):
            line = lines[i]
            if line.strip() == "end" and len(line) - len(line.lstrip()) == indent:
                return i + 1
        return start

    depth = 0
    opened = False

    for i in range(index, limit):
        line = re.sub(r"//.*$|#.*$", "", lines[i]) if language != "shell" else re.sub(r"#.*$", "", lines[i])
        line = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", line)
        for char in line:
            if char == "{":
                depth += 1
                opened = True
            elif char == "}":
                depth -= 1
        if opened and depth <= 0:
            return i + 1
        # No block opened within a few lines: single-line / expression body.
        if not opened and i - index >= 3:
            break

    return start


def extract_symbols(file_path: str, content: str, language: str) -> list[dict]:
    """Regex-based symbols (name, type, real start/end lines) for ``language``."""
    lines = content.splitlines()
    symbols = []
    seen_lines = set()

    for number, line in enumerate(lines, 1):
        for pattern, symbol_type in LANGUAGE_PATTERNS.get(language, []):
            match = pattern.search(line)
            if not match:
                continue
            name = match.group("name")
            if not name or name in _KEYWORDS or number in seen_lines:
                continue
            seen_lines.add(number)
            symbols.append({
                "name": name,
                "type": symbol_type,
                "language": language,
                "execution_mode": "async" if re.search(r"\b(async|suspend)\b", line) else "sync",
                "start_line": number,
                "end_line": block_end(lines, number, language),
            })
            break

    return symbols
