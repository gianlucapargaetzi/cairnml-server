"""Datachunk-backed files of a run and of a project: links into the content store, skips and propagation (files.py)."""

import hashlib
import os
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from apiserver.database.model.datachunk import Datachunk, DatachunkState
from apiserver.database.model.model import Model
from apiserver.database.model.task.task import Artifact, Execution, ModelItem, Models, Task
from apiserver.export import layout
from apiserver.export.errors import DatastoreUnreachable
from apiserver.export.files import export_project_models, export_run_files
from apiserver.export.report import ExportReport
from apiserver.export.sinks import DirectorySink
from apiserver.tests.db import ensure_db
from apiserver.tests.export_support import FakeObjectReader, new_id

ensure_db()


def _save_chunk(company: str, task_id: str, kind: str, name: str, data: bytes, **overrides) -> tuple[Datachunk, dict]:
    """Save a stored Datachunk for data; returns it and the bucket object it points to."""
    key = f"{new_id()}/{name}"
    fields = {
        "id": new_id(),
        "company": company,
        "task": task_id,
        "kind": kind,
        "bucket": kind,
        "key": key,
        "name": name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "state": DatachunkState.stored,
        "created": datetime.utcnow(),
        "stored": datetime.utcnow(),
    }
    fields.update(overrides)
    chunk = Datachunk(**fields)
    chunk.save()
    return chunk, {(kind, key): data}


def _save_task(company: str, artifacts: dict | None = None, outputs: list | None = None) -> Task:
    # The server keys the map by a hash of the artifact's name and its mode; the name itself is the artifact's key.
    keyed = {}
    for name, art in (artifacts or {}).items():
        art.key = name
        keyed[f"{hashlib.md5(name.encode()).hexdigest()}_output"] = art
    task = Task(
        id=new_id(),
        company=company,
        user="user",
        name=f"run-{new_id()[:8]}",
        type="training",
        created=datetime.utcnow(),
        execution=Execution(artifacts=keyed),
        models=Models(output=outputs or []),
    )
    task.save()
    return task


def _artifact(uri: str) -> Artifact:
    return Artifact(key="k", type="json", uri=uri, hash="", content_size=0, timestamp=0)


def _save_model(company: str, task_id: str, uri: str, name: str | None = None) -> Model:
    model = Model(
        id=new_id(),
        company=company,
        user="user",
        name=name or f"model-{new_id()[:8]}",
        created=datetime.utcnow(),
        task=task_id,
        uri=uri,
        framework="sklearn",
        comment="a model",
        tags=["t"],
        system_tags=[],
        design={"layers": 2},
        ready=True,
    )
    model.save()
    return model


class CountingReader(FakeObjectReader):
    """A FakeObjectReader that counts how often an object is opened."""

    def __init__(self, objects: dict) -> None:
        super().__init__(objects)
        self.opens = 0

    def open(self, bucket: str, key: str):
        self.opens += 1
        return super().open(bucket, key)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_artifact_is_a_link_into_the_store_with_the_indexed_hash(tmp_path):
    company = new_id()
    data = b'{"accuracy": 0.9}'
    chunk, objects = _save_chunk(company, new_id(), "artifact", "result.json", data)
    task = _save_task(company, {"metrics": _artifact(f"datachunk://artifact/{chunk.task}/result.json")})
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [], [], report)
    sink.close()

    place = tmp_path / "out/projects/p/runs/r/artifacts/metrics/result.json"
    assert place.is_symlink()
    assert place.read_bytes() == data
    assert _sha(place) == chunk.sha256
    meta = _yaml(tmp_path / "out/projects/p/runs/r/artifacts/metrics/artifact.yaml")
    assert meta["exported"] is True
    assert meta["sha256"] == chunk.sha256
    assert meta["size"] == len(data)
    assert report.to_dict()["counts"]["artifacts"] == 1
    assert report.to_dict()["counts"]["files"] == 1  # the stored files linked, the AC-15 "files"
    assert report.to_dict()["skipped"] == []


def test_every_path_written_matches_the_layout(tmp_path):
    company = new_id()
    chunk, objects = _save_chunk(company, new_id(), "artifact", "result.json", b"{}")
    task = _save_task(company, {"metrics": _artifact(f"datachunk://artifact/{chunk.task}/result.json")})
    sink = DirectorySink(tmp_path / "out")
    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [], [], ExportReport())
    sink.close()

    written = sorted(
        str(path.relative_to(tmp_path / "out")) for path in (tmp_path / "out").rglob("*") if not path.is_dir()
    )
    assert written
    for path in written:
        assert layout.matches(path), path


def test_artifact_with_an_outside_address_has_metadata_only(tmp_path):
    company = new_id()
    task = _save_task(company, {"remote": _artifact("s3://other/x")})
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader({}), "projects/p/runs/r", task, [], [], report)
    sink.close()

    folder = tmp_path / "out/projects/p/runs/r/artifacts/remote"
    assert sorted(os.listdir(folder)) == ["artifact.yaml"]
    meta = _yaml(folder / "artifact.yaml")
    assert meta["exported"] is False
    assert meta["reason"] == "stored outside CairnML"
    assert meta["original_address"] == "s3://other/x"
    assert not (tmp_path / "out/.store").exists()
    assert report.to_dict()["skipped"] == []


def test_missing_object_is_skipped_and_leaves_no_link(tmp_path):
    company = new_id()
    chunk, _ = _save_chunk(company, new_id(), "artifact", "result.json", b"{}")
    task = _save_task(company, {"metrics": _artifact(f"datachunk://artifact/{chunk.task}/result.json")})
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader({}), "projects/p/runs/r", task, [], [], report)
    sink.close()

    assert not os.path.lexists(tmp_path / "out/projects/p/runs/r/artifacts/metrics/result.json")
    skipped = report.to_dict()["skipped"]
    assert len(skipped) == 1
    assert skipped[0]["item"] == "projects/p/runs/r/artifacts/metrics/result.json"
    assert skipped[0]["reason"]


def test_missing_index_row_is_skipped_and_leaves_no_link(tmp_path):
    company = new_id()
    task = _save_task(company, {"metrics": _artifact(f"datachunk://artifact/{new_id()}/nothing.json")})
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader({}), "projects/p/runs/r", task, [], [], report)
    sink.close()

    assert not os.path.lexists(tmp_path / "out/projects/p/runs/r/artifacts/metrics/nothing.json")
    assert len(report.to_dict()["skipped"]) == 1


def test_short_object_is_skipped_and_its_key_is_never_linked(tmp_path):
    company = new_id()
    data = b"short"
    chunk, objects = _save_chunk(company, new_id(), "artifact", "result.json", data, size=len(data) + 10)
    task = _save_task(
        company,
        {
            "first": _artifact(f"datachunk://artifact/{chunk.task}/result.json"),
            "second": _artifact(f"datachunk://artifact/{chunk.task}/result.json"),
        },
    )
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [], [], report)
    sink.close()

    assert not os.path.lexists(tmp_path / "out/projects/p/runs/r/artifacts/first/result.json")
    assert not os.path.lexists(tmp_path / "out/projects/p/runs/r/artifacts/second/result.json")
    assert len(report.to_dict()["skipped"]) == 2


def test_the_same_chunk_used_twice_is_stored_once_with_two_links(tmp_path):
    company = new_id()
    data = b"shared bytes"
    chunk, objects = _save_chunk(company, new_id(), "artifact", "shared.bin", data)
    uri = f"datachunk://artifact/{chunk.task}/shared.bin"
    task = _save_task(company, {"a": _artifact(uri), "b": _artifact(uri)})
    reader, sink = CountingReader(objects), DirectorySink(tmp_path / "out")

    export_run_files(sink, reader, "projects/p/runs/r", task, [], [], ExportReport())
    sink.close()

    assert reader.opens == 1
    stored = os.listdir(tmp_path / "out/.store")
    assert stored == [f"sha256-{chunk.sha256}"]
    for name in ("a", "b"):
        link = tmp_path / f"out/projects/p/runs/r/artifacts/{name}/shared.bin"
        assert link.is_symlink()
        assert link.read_bytes() == data


def test_run_model_is_written_under_the_run_with_its_metadata(tmp_path):
    company = new_id()
    chunk, objects = _save_chunk(company, new_id(), "model", "model.pkl", b"weights")
    model = _save_model(company, chunk.task, f"datachunk://model/{chunk.task}/model.pkl", name="my-model")
    task = _save_task(company, outputs=[ModelItem(name="trained", model=model.id)])
    sink = DirectorySink(tmp_path / "out")

    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [model], [], ExportReport())
    sink.close()

    folder = tmp_path / "out/projects/p/runs/r/models/my-model"
    assert (folder / "model.pkl").read_bytes() == b"weights"
    meta = _yaml(folder / "model.yaml")
    assert meta["exported"] is True
    assert meta["framework"] == "sklearn"
    assert meta["design"] == {"layers": 2}
    assert meta["sha256"] == chunk.sha256


def test_project_model_without_a_run_is_written_under_the_project(tmp_path):
    company = new_id()
    chunk, objects = _save_chunk(company, new_id(), "model", "weights.bin", b"project weights")
    model = _save_model(company, chunk.task, f"datachunk://model/{chunk.task}/weights.bin", name="orphan")
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_project_models(sink, FakeObjectReader(objects), "proj", [model], report)
    sink.close()

    folder = tmp_path / f"out/projects/proj/models/orphan__{model.id}"
    assert (folder / "weights.bin").read_bytes() == b"project weights"
    assert _yaml(folder / "model.yaml")["exported"] is True
    assert report.to_dict()["counts"]["models"] == 1


def test_debug_reference_is_written_under_debug_samples(tmp_path):
    company = new_id()
    chunk, objects = _save_chunk(company, new_id(), "debug", "pic.png", b"\x89PNG bytes")
    task = _save_task(company)
    refs = [{"metric": "images", "variant": "sample", "iter": 3, "url": f"datachunk://debug/{chunk.task}/pic.png"}]
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [], refs, report)
    sink.close()

    place = tmp_path / "out/projects/p/runs/r/debug-samples/images/sample/3_pic.png"
    assert place.is_symlink()
    assert _sha(place) == chunk.sha256
    assert report.to_dict()["counts"]["debug_samples"] == 1


def test_a_missing_debug_object_is_skipped(tmp_path):
    company = new_id()
    chunk, _ = _save_chunk(company, new_id(), "debug", "pic.png", b"bytes")
    task = _save_task(company)
    refs = [{"metric": "images", "variant": "sample", "iter": 1, "url": f"datachunk://debug/{chunk.task}/pic.png"}]
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader({}), "projects/p/runs/r", task, [], refs, report)
    sink.close()

    assert not os.path.lexists(tmp_path / "out/projects/p/runs/r/debug-samples/images/sample/1_pic.png")
    assert len(report.to_dict()["skipped"]) == 1


def test_datastore_unreachable_propagates_from_the_reader(tmp_path):
    class DownReader(FakeObjectReader):
        def open(self, bucket: str, key: str):
            raise DatastoreUnreachable("object storage is down")

    company = new_id()
    chunk, objects = _save_chunk(company, new_id(), "artifact", "result.json", b"{}")
    task = _save_task(company, {"metrics": _artifact(f"datachunk://artifact/{chunk.task}/result.json")})
    sink = DirectorySink(tmp_path / "out")

    with pytest.raises(DatastoreUnreachable):
        export_run_files(sink, DownReader(objects), "projects/p/runs/r", task, [], [], ExportReport())


def test_object_with_the_right_size_but_another_hash_is_skipped_and_not_linked(tmp_path):
    company = new_id()
    task_id = new_id()
    chunk, objects = _save_chunk(company, task_id, "artifact", "data.bin", b"the real bytes")
    objects[(chunk.bucket, chunk.key)] = b"other  bytes!!"  # same length, different content
    task = _save_task(company, {"a": _artifact(f"datachunk://artifact/{task_id}/data.bin")})
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [], [], report)
    sink.close()

    folder = tmp_path / "out/projects/p/runs/r/artifacts/a"
    assert sorted(os.listdir(folder)) == ["artifact.yaml"]
    assert _yaml(folder / "artifact.yaml")["exported"] is False
    assert len(report.to_dict()["skipped"]) == 1


def test_a_stored_name_that_is_a_path_gives_the_file_its_last_part_and_the_artifact_its_own_name(tmp_path):
    company = new_id()
    task_id = new_id()
    name = "proj/run.abc/artifacts/metrics/result.json"  # what the server stores: a path under the run
    chunk, objects = _save_chunk(company, task_id, "artifact", name, b"{}")
    task = _save_task(company, {"metrics": _artifact(f"datachunk://artifact/{task_id}/{name}")})
    sink, report = DirectorySink(tmp_path / "out"), ExportReport()

    export_run_files(sink, FakeObjectReader(objects), "projects/p/runs/r", task, [], [], report)
    sink.close()

    folder = tmp_path / "out/projects/p/runs/r/artifacts/metrics"
    assert sorted(os.listdir(folder)) == ["artifact.yaml", "result.json"]
    assert _yaml(folder / "artifact.yaml")["name"] == "metrics"
    assert report.to_dict()["skipped"] == []
