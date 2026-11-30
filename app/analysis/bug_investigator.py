import re


def extract_stack_frames(stack_trace: str):

    frames = []

    python_matches = re.findall(
        r'File "([^"]+)", line (\d+), in ([^\n]+)',
        stack_trace,
    )
    frames.extend(
        {"file": file_path, "line": int(line), "function": function.strip()}
        for file_path, line, function in python_matches
    )

    javascript_matches = re.findall(
        r'at (.+?) \(([^()]+):(\d+):(\d+)\)',
        stack_trace,
    )
    frames.extend(
        {"file": file_path, "line": int(line), "function": function.strip()}
        for function, file_path, line, column in javascript_matches
    )

    java_matches = re.findall(
        r'at ([\w.$]+)\(([^:]+):(\d+)\)',
        stack_trace,
    )
    frames.extend(
        {"file": file_path, "line": int(line), "function": function.rsplit(".", 1)[-1]}
        for function, file_path, line in java_matches
    )

    unique = []
    seen = set()
    for frame in frames:
        key = (frame["file"], frame["line"], frame["function"])
        if key not in seen:
            seen.add(key)
            unique.append(frame)

    return unique


def investigate_bug(repository_id, stack_trace):

    frames = extract_stack_frames(stack_trace)

    if not frames:
        return {
            "message": "No Python stack frames detected.",
            "frames": [],
            "related_code": []
        }

    try:
        from app.services.vector_service import search_code
    except ImportError:
        return {
            "frames": frames,
            "related_code": [],
            "status": "vector_search_unavailable",
            "message": "ChromaDB is not installed in this environment."
        }

    results = []

    for frame in frames:

        query = (
            f"Function {frame['function']} "
            f"in file {frame['file']} "
            f"around line {frame['line']}"
        )

        matches = search_code(
            repository_id,
            query,
            limit=3
        )

        results.extend(matches)

    return {
        "frames": frames,
        "related_code": results
    }
