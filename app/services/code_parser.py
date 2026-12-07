import ast


def parse_python_file(file_path, source_code):
    """Extract functions, methods and classes from Python source.

    Methods are named ``ClassName.method`` (nested classes ``Outer.Inner``)
    so they stay distinguishable from module-level functions.
    """

    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return []

    symbols = []

    def visit(parent, class_path):
        for node in ast.iter_child_nodes(parent):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                is_async = isinstance(node, ast.AsyncFunctionDef)
                name = f"{class_path}.{node.name}" if class_path else node.name
                symbols.append({
                    "name": name,
                    "type": "async_function" if is_async else "function",
                    "execution_mode": "async" if is_async else "sync",
                    "language": "python",
                    "signature": ast.unparse(node.args) if hasattr(ast, "unparse") else node.name,
                    "file_path": file_path,
                    "start_line": node.lineno,
                    "end_line": node.end_lineno,
                    "code": ast.get_source_segment(source_code, node),
                })
                # Functions nested in functions keep their plain name.
                visit(node, "")

            elif isinstance(node, ast.ClassDef):
                name = f"{class_path}.{node.name}" if class_path else node.name
                symbols.append({
                    "name": name,
                    "type": "class",
                    "file_path": file_path,
                    "start_line": node.lineno,
                    "end_line": node.end_lineno,
                    "code": ast.get_source_segment(source_code, node),
                })
                visit(node, name)

            else:
                visit(node, class_path)

    visit(tree, "")
    return symbols
