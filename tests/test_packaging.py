import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_version_metadata_and_license() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.1.0"' in text
    assert 'mcplint = "mcplint.cli:main"' in text
    assert "dependencies = []" in text
    assert 'requires-python = ">=3.10"' in text
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert license_text.startswith("MIT License")
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for version in ("3.10", "3.11", "3.12"):
        assert version in workflow


def test_runtime_sources_import_only_the_standard_library() -> None:
    roots = [ROOT / "src" / "mcplint", ROOT / "examples"]
    for root in roots:
        for path in root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level or not node.module:
                        continue
                    modules = [node.module.split(".")[0]]
                else:
                    continue
                for module in modules:
                    assert module in sys.stdlib_module_names or module == "mcplint", (
                        f"{path} imports {module}"
                    )
