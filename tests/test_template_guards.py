"""Checks on the templates, and on the tests, the sdist and the docs, as they are committed.

basilisk's build reads the ``.py`` files of an entry folder in name order, extracts every ``@query`` / ``@update``
method, and keeps the first declaration of each name. A guarded method declared again without its guard in a file
read earlier would be the one built, open to every caller. The first check reads the declarations in the build's
order (no build needed).
"""

import ast
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENTRY_FOLDERS = sorted(
    {p.parent for p in (ROOT / "templates").glob("*/src/**/main.py")}
    | {ROOT / "tests/test_canister/src"}
)


def declared(folder: Path) -> dict[str, list[tuple[str, object]]]:
    """{method name: [(file, guard expression or None), ...]} over the folder's .py files, in the build's order."""
    out = {}
    for path in sorted(folder.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.FunctionDef):
                continue
            for d in node.decorator_list:
                call = d if isinstance(d, ast.Call) else None
                name = call.func if call else d
                if isinstance(name, ast.Name) and name.id in ("query", "update"):
                    guard = next(
                        (
                            kw.value
                            for kw in (call.keywords if call else [])
                            if kw.arg == "guard"
                        ),
                        None,
                    )
                    out.setdefault(node.name, []).append((path.name, guard))
    return out


@pytest.mark.parametrize(
    "folder", ENTRY_FOLDERS, ids=lambda p: str(p.relative_to(ROOT))
)
def test_no_method_is_declared_twice_and_every_guard_is_a_plain_name(folder):
    methods = declared(folder)
    twice = {
        name: [f for f, _ in where] for name, where in methods.items() if len(where) > 1
    }
    assert not twice, f"declared more than once (the build keeps the first): {twice}"
    for name, [(file, guard)] in methods.items():
        assert guard is None or isinstance(
            guard, ast.Name
        ), f"{file}: {name}'s guard is not a plain name"


@pytest.mark.parametrize("name", ["file_registry", "tip_jar"])
def test_a_withdrawn_template_keeps_only_its_readme(name):
    """No code of these is kept here: file_registry has its own repository, tip_jar is being rewritten."""
    folder = ROOT / "templates" / name
    assert sorted(p.name for p in folder.iterdir()) == ["README.md"]


def test_the_file_registry_readme_points_to_its_repository():
    readme = (ROOT / "templates" / "file_registry" / "README.md").read_text()
    assert "https://github.com/smart-social-contracts/file-registry" in readme


TODO_LIST = ROOT / "templates" / "todo_list"


def basilisk_features(main_py: Path) -> list:
    """The module's ``__basilisk_features__`` list, as the build reads it ([] when absent)."""
    for node in ast.parse(main_py.read_text()).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__basilisk_features__"
            for t in node.targets
        ):
            return ast.literal_eval(node.value)
    return []


def test_the_todo_list_has_no_browse_and_needs_a_basilisk_that_guards_it():
    """The lists are owner-only, and __browse__ shows every stable structure (controllers only from basilisk 0.15.2)."""
    assert "browse" not in basilisk_features(TODO_LIST / "src" / "main.py")
    requirements = (TODO_LIST / "requirements.txt").read_text().split()
    assert "ic-basilisk>=0.15.2" in requirements


PYTHON_FILES = sorted(
    p
    for p in [*(ROOT / "tests").glob("*.py"), *(ROOT / "templates").rglob("*.py")]
    if ".basilisk" not in p.parts
)


@pytest.mark.parametrize("path", PYTHON_FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_script_sets_the_default_identity(path):
    """Tests and template scripts call as another identity with --identity, so a failure cannot leave it switched."""
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.List):
            words = [e.value for e in node.elts if isinstance(e, ast.Constant)]
            assert (
                words[:3] != ["icp", "identity", "default"] or len(node.elts) == 3
            ), f"line {node.lineno} sets the default identity"


@pytest.mark.parametrize(
    "module",
    ["tests.conftest", "tests.test_fx", "tests.test_vetkeys", "tests.test_wallet"],
)
def test_the_canister_tests_default_to_the_local_test_canister(module, monkeypatch):
    """A live network is used only when BASILISK_TEST_NETWORK names it."""
    monkeypatch.delenv("BASILISK_TEST_NETWORK", raising=False)
    monkeypatch.delenv("BASILISK_TEST_CANISTER", raising=False)
    mod = importlib.import_module(module)
    assert (mod._get_network(), mod._get_canister()) == ("local", "shell_test")


def test_the_sdist_ships_no_tests():
    """They need the repository (tests/test_canister, scripts/, templates/): they run from a checkout."""
    assert "prune tests" in (ROOT / "MANIFEST.in").read_text().splitlines()


def test_the_docs_name_the_basilisk_that_keeps_browse_for_controllers():
    doc = (ROOT / "docs" / "SCHEMA_UPGRADE_CHECKING.md").read_text()
    assert "ic-basilisk>=0.15.2" in doc
    assert "public by default" not in doc
