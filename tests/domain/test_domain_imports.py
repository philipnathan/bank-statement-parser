"""The domain layer must stay free of third-party and project imports."""

import ast
import sys
from pathlib import Path

DOMAIN_DIR = Path(__file__).resolve().parents[2] / "app" / "domain"


def _imported_roots(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    roots: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])

    return roots


def test_domain_imports_only_the_standard_library() -> None:
    external: dict[str, set[str]] = {}

    for source in sorted(DOMAIN_DIR.glob("*.py")):
        for root in _imported_roots(source):
            if root not in sys.stdlib_module_names:
                external.setdefault(source.name, set()).add(root)

    assert external == {}
