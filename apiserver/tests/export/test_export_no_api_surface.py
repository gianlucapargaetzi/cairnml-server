"""Static checks for V-2 (AC-2): the export adds no API action, and no service imports the export.

Rules:
- An action is a top-level block of a schema file in apiserver/schema/services/*.conf, written as an identifier
  at column 0 followed by `{` (nested version and request blocks are indented, so they are not matched).
  No action name may contain "export" in any case.
- A service module (apiserver/services/**/*.py) must not import apiserver.export: `import apiserver.export...`,
  `from apiserver.export... import ...`, `from apiserver import export`, or the relative forms of the same.
"""

import ast
import re
from pathlib import Path

SERVICES_CONF = Path(__file__).resolve().parents[3] / "apiserver" / "schema" / "services"
SERVICES_CODE = Path(__file__).resolve().parents[3] / "apiserver" / "services"

ACTION_LINE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*\{", re.MULTILINE)


def actions_named_export(conf_text: str) -> list[str]:
    """The action names in a schema file whose name contains 'export' (any case)."""
    return [name for name in ACTION_LINE.findall(conf_text) if "export" in name.lower()]


def imports_export(source: str) -> list[str]:
    """Descriptions of every import in a module's source that reaches apiserver.export."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "apiserver.export" or alias.name.startswith("apiserver.export."):
                    found.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 0:
                if module == "apiserver.export" or module.startswith("apiserver.export."):
                    found.append(f"from {module} import ...")
                elif module == "apiserver" and any(alias.name == "export" for alias in node.names):
                    found.append("from apiserver import export")
            elif (
                module == "export"
                or module.startswith("export.")
                or (module == "" and any(alias.name == "export" for alias in node.names))
            ):
                found.append(f"relative import of export in {'.' * node.level}{module}")
    return found


def test_schema_has_actions_to_check():
    # Guards the check itself: if the pattern matched nothing, the test below would pass for the wrong reason.
    names = [name for path in SERVICES_CONF.glob("*.conf") for name in ACTION_LINE.findall(path.read_text())]

    assert "prepare_upload" in names
    assert len(names) > 100


def test_no_action_name_contains_export():
    hits = {}
    for path in sorted(SERVICES_CONF.glob("*.conf")):
        found = actions_named_export(path.read_text())
        if found:
            hits[path.name] = found

    assert hits == {}


def test_no_service_module_imports_the_export():
    hits = {}
    for path in sorted(SERVICES_CODE.rglob("*.py")):
        found = imports_export(path.read_text())
        if found:
            hits[str(path.relative_to(SERVICES_CODE))] = found

    assert hits == {}


def test_action_check_flags_an_export_action_on_a_synthetic_schema():
    synthetic = 'export_archive {\n"2.8" {\n  description = "x"\n}\n}\n'

    assert actions_named_export(synthetic) == ["export_archive"]
    assert actions_named_export('Export_All {\n  "1.0" {}\n}\n') == ["Export_All"]


def test_action_check_ignores_nested_export_words():
    # 'export' inside a description or an indented block is not an action name.
    text = 'prepare_upload {\n"2.8" {\n  description = "export the data"\n  export_hint {\n  }\n}\n}\n'

    assert actions_named_export(text) == []


def test_import_check_flags_each_import_form():
    assert imports_export("import apiserver.export.plan\n") == ["import apiserver.export.plan"]
    assert imports_export("from apiserver.export.plan import estimate\n") == ["from apiserver.export.plan import ..."]
    assert imports_export("from apiserver import export\n") == ["from apiserver import export"]


def test_import_check_ignores_unrelated_imports():
    assert imports_export("import apiserver.exporter\nfrom apiserver.services import utils\n") == []
