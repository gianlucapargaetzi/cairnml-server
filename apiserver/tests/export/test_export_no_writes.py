"""Static check for V-17 (AC-17): the export package writes nothing to MongoDB, Elasticsearch, object storage or Redis.

It parses every apiserver/export/*.py with ast (comments and strings do not count) and flags:
- calls to ALWAYS_WRITE names on any receiver: save, delete, insert, insert_one, insert_many, update_one,
  update_many, delete_one, delete_many, replace_one, bulk, bulk_write, drop, delete_object;
- `put_object(...)` on any receiver except `sink`, `self` or `self.sink` (the export's own Sink; boto's client
  is named `client` and is flagged);
- `update`, `index` and `create` only when the receiver is named like a store: a name ending in `objects`, or
  one of es, client, collection, db (so `hash.update(...)`, `facts.update(...)` and `set.update(...)` pass);
- imports of a module whose dotted name contains `redis` or `keycloak`.
"""

import ast
from pathlib import Path

EXPORT_DIR = Path(__file__).resolve().parents[3] / "apiserver" / "export"

ALWAYS_WRITE = {
    "save",
    "delete",
    "insert",
    "insert_one",
    "insert_many",
    "update_one",
    "update_many",
    "delete_one",
    "delete_many",
    "replace_one",
    "bulk",
    "bulk_write",
    "drop",
    "delete_object",
}
PUT_OBJECT_OWNERS = {"sink", "self"}
STORE_ONLY_WRITE = {"update", "index", "create"}
STORE_RECEIVERS = {"es", "client", "collection", "db"}
FORBIDDEN_MODULE_PARTS = ("redis", "keycloak")


def _receiver_name(node: ast.expr) -> str:
    """The last name of the object a method is called on: `x` for x.m(), `sink` for self.sink.m()."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def write_calls(source: str) -> list[str]:
    """Descriptions of every write-like call in a module's source."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        method = node.func.attr
        owner = _receiver_name(node.func.value)
        flagged = (
            method in ALWAYS_WRITE
            or (method == "put_object" and owner not in PUT_OBJECT_OWNERS)
            or (method in STORE_ONLY_WRITE and (owner in STORE_RECEIVERS or owner.endswith("objects")))
        )
        if flagged:
            found.append(f"{owner or '?'}.{method}() at line {node.lineno}")
    return found


def forbidden_imports(source: str) -> list[str]:
    """Descriptions of every import of redis or a Keycloak client in a module's source."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules = [node.module]
        else:
            continue
        for module in modules:
            if any(part in module.lower() for part in FORBIDDEN_MODULE_PARTS):
                found.append(f"import of {module} at line {node.lineno}")
    return found


def test_export_modules_are_found():
    # Guards the scan itself: an empty file list would make the tests below pass for the wrong reason.
    assert len(list(EXPORT_DIR.glob("*.py"))) >= 10


def test_no_write_calls_in_export_modules():
    hits = {}
    for path in sorted(EXPORT_DIR.glob("*.py")):
        found = write_calls(path.read_text())
        if found:
            hits[path.name] = found

    assert hits == {}


def test_no_redis_or_keycloak_imports_in_export_modules():
    hits = {}
    for path in sorted(EXPORT_DIR.glob("*.py")):
        found = forbidden_imports(path.read_text())
        if found:
            hits[path.name] = found

    assert hits == {}


def test_a_document_save_is_flagged():
    assert write_calls("def f(doc):\n    doc.save()\n") == ["doc.save() at line 2"]


def test_a_redis_import_is_flagged():
    assert forbidden_imports("import redis\n") == ["import of redis at line 1"]
    assert forbidden_imports("from redis.asyncio import Redis\n") == ["import of redis.asyncio at line 1"]
    assert forbidden_imports("from keycloak import KeycloakAdmin\n") == ["import of keycloak at line 1"]


def test_the_export_own_sink_and_hashes_are_not_flagged():
    source = (
        "import hashlib\n"
        "h = hashlib.sha256()\n"
        "h.update(b'x')\n"
        "sink.put_object('k', 1, stream)\n"
        "self.sink.put_object('k', 1, stream)\n"
        "self.put_object('k', 1, stream)\n"
        "facts.update(size=1)\n"
    )

    assert write_calls(source) == []


def test_boto_style_put_object_and_store_updates_are_flagged():
    source = "client.put_object(Bucket='b', Key='k')\nes.index(index='i', body={})\nmongo_objects.update(x)\n"

    assert write_calls(source) == [
        "client.put_object() at line 1",
        "es.index() at line 2",
        "mongo_objects.update() at line 3",
    ]
