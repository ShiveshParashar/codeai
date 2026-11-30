import ast


def parse_python_file(file_path, source_code):

    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return []

    symbols = []

    for node in ast.walk(tree):

        if isinstance(
            node,
            (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            is_async = isinstance(node, ast.AsyncFunctionDef)
            symbols.append({
                "name": node.name,
                "type": "async_function" if is_async else "function",
                "execution_mode": "async" if is_async else "sync",
                "language": "python",
                "signature": ast.unparse(node.args) if hasattr(ast, "unparse") else node.name,
                "file_path": file_path,
                "start_line": node.lineno,
                "end_line": node.end_lineno,
                "code": ast.get_source_segment(
                    source_code, node
                )
            })

        elif isinstance(node, ast.ClassDef):
            symbols.append({
                "name": node.name,
                "type": "class",
                "file_path": file_path,
                "start_line": node.lineno,
                "end_line": node.end_lineno,
                "code": ast.get_source_segment(
                    source_code, node
                )
            })

    return symbols
