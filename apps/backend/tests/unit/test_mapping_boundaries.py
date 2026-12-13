import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MAPPING_ROOT = BACKEND_ROOT / "src" / "relay" / "ingestion" / "mapping"
UNIT_ROOT = BACKEND_ROOT / "tests" / "unit"

FORBIDDEN = (
    "fastapi",
    "openai",
    "sqlalchemy",
    "psycopg",
    "alembic",
    "httpx",
    "starlette",
    "relationships",
)


def imported_names(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                found.append(node.module)
            found.extend(alias.name for alias in node.names)
    return found


def test_mapping_package_has_no_runtime_or_relationship_imports():
    paths = list(MAPPING_ROOT.rglob("*.py"))

    assert paths
    for path in paths:
        for name in imported_names(path):
            lowered = name.lower()
            assert not any(forbidden in lowered for forbidden in FORBIDDEN), (path, name)


def test_unit_tests_do_not_import_http_database_or_openai():
    allowed = {
        "test_relationship_definitions.py": {"sqlalchemy"},
    }
    for path in UNIT_ROOT.rglob("*.py"):
        extras = allowed.get(path.name, set())
        for name in imported_names(path):
            root = name.lower().split(".", 1)[0]
            if root in extras:
                continue
            assert root not in {"fastapi", "openai", "sqlalchemy", "psycopg"}, (path.name, name)
