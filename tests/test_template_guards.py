"""The guarded methods of the templates are the ones the built canister exposes.

basilisk's build reads the ``.py`` files of the entry folder in name order, extracts every ``@query`` / ``@update``
method, and keeps the first declaration of each name. A guarded method declared again without its guard in a file
read earlier would be the one built, open to every caller. These tests read the method metadata as the build makes it:
from basilisk's own extraction in the build's order (no build needed), and from a built wasm when
BASILISK_TEMPLATE_WASM names a template.
"""

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENTRY_FOLDERS = sorted(
    {p.parent for p in (ROOT / "templates").glob("*/src/**/main.py")}
    | {ROOT / "tests/test_canister/src"}
)
TIP_JAR = ROOT / "templates" / "tip_jar"
CONTROLLERS_ONLY = {
    name: "guard_against_non_controllers"
    for name in (
        "withdraw",
        "read_secret_notes",
        "read_file_endpoint",
        "list_files",
        "write_file_endpoint",
        "download_page",
        "start_fx_timer",
        "schedule_once",
        "__shell__",
    )
}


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


def built_metadata_from_source(folder: Path) -> dict[str, dict]:
    """The methods as basilisk's build keeps them: its own extraction over the entry folder's files in name order,
    the first of each name."""
    extract = pytest.importorskip(
        "basilisk.wasm_manipulator"
    ).extract_methods_from_python
    source = "\n".join(p.read_text() for p in sorted(folder.glob("*.py")))
    kept = {}
    for m in extract(source)[0]:
        kept.setdefault(m["name"], m)
    return kept


def test_the_tip_jar_build_keeps_the_guard_of_its_controller_only_methods():
    methods = built_metadata_from_source(TIP_JAR / "src" / "backend")
    assert {
        name: (methods.get(name) or {}).get("guard") for name in CONTROLLERS_ONLY
    } == CONTROLLERS_ONLY


def test_the_tip_jar_turns_browse_off():
    """basilisk's __browse__ answers every caller with the stable memory, the notes included."""
    tree = ast.parse((TIP_JAR / "src" / "backend" / "main.py").read_text())
    features = next(
        ast.literal_eval(n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and any(
            isinstance(t, ast.Name) and t.id == "__basilisk_features__"
            for t in n.targets
        )
    )
    assert "browse" not in features
    for did in (
        TIP_JAR / "tip_jar_backend.did",
        TIP_JAR / "src" / "backend" / "tip_jar_backend.did",
    ):
        assert "__browse__" not in did.read_text(), did


def test_the_file_registry_folder_only_points_to_its_repository():
    """The registry is kept in its own repository; this folder holds no copy of its code."""
    folder = ROOT / "templates" / "file_registry"
    assert sorted(p.name for p in folder.iterdir()) == ["README.md"]
    assert (
        "https://github.com/smart-social-contracts/file-registry"
        in (folder / "README.md").read_text()
    )


def wasm_metadata(wasm: bytes) -> dict:
    """The method metadata basilisk writes into the wasm: one JSON object, keys sorted, from `{"lifecycle":`."""
    at = wasm.find(b'{"lifecycle":')
    assert at >= 0, "no method metadata in the wasm"
    return json.JSONDecoder().raw_decode(wasm[at:].decode("utf-8", "replace"))[0]


@pytest.mark.skipif(
    not os.path.isfile(os.environ.get("BASILISK_TEMPLATE_WASM", "")),
    reason="BASILISK_TEMPLATE_WASM names no template to build on",
)
def test_the_built_tip_jar_guards_its_controller_only_methods(tmp_path):
    work = tmp_path / "tip_jar"
    shutil.copytree(
        TIP_JAR,
        work,
        ignore=shutil.ignore_patterns(".basilisk", "node_modules", ".icp"),
    )
    subprocess.run(
        [sys.executable, "-m", "basilisk", "tip_jar_backend", "src/backend/main.py"],
        cwd=work,
        check=True,
        capture_output=True,
        timeout=600,
        env={
            **os.environ,
            "CANISTER_CANDID_PATH": "./tip_jar_backend.did",
            "PYTHONHASHSEED": "0",
        },
    )
    meta = wasm_metadata(
        (work / ".basilisk" / "tip_jar_backend" / "tip_jar_backend.wasm").read_bytes()
    )
    guards = {m["name"]: m.get("guard") for m in meta["methods"]}
    for name, guard in CONTROLLERS_ONLY.items():
        assert (
            guards.get(name) == guard
        ), f"{name} is built with guard {guards.get(name)!r}"
    assert "__browse__" not in guards
    assert (work / "tip_jar_backend.did").read_text() == (
        TIP_JAR / "tip_jar_backend.did"
    ).read_text(), "the committed tip_jar_backend.did is not what the build writes"
