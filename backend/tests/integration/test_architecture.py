"""检查依赖方向：公共代码不依赖业务，路由不直接查库。"""

import ast
from pathlib import Path

root = Path(__file__).resolve().parents[2] / "app"


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Call):
            func = node.func
            called = ""
            if isinstance(func, ast.Name):
                called = func.id
            elif isinstance(func, ast.Attribute):
                called = func.attr
            if called in {"import_module", "__import__"}:
                names.append("dynamic-import")
    return names


def test_dependency_direction():
    assert (root / "main.py").is_file()
    violations: list[str] = []
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        names = _imports(path)
        text = path.read_text(encoding="utf-8")
        if relative.startswith("core/") or relative.startswith("shared/"):
            if any(name.startswith(("app.ai", "app.modules", "app.main")) for name in names):
                violations.append(relative)
            if "dynamic-import" in names:
                violations.append(relative + ":dynamic")
        if relative.startswith("shared/"):
            blocked = ("fastapi", "starlette", "sqlalchemy")
            if any(name == item or name.startswith(item + ".") for name in names for item in blocked):
                violations.append(relative + ":framework")
        if path.name == "router.py" and any("repository" in name for name in names):
            violations.append(relative + ":repository")
        if relative.startswith("modules/") and (".commit(" in text or ".rollback(" in text):
            violations.append(relative + ":commit")
    assert violations == []
