"""Runs INSIDE the stack's apiserver container (``python3 - < export_server_seed.py``) to prepare what the SDK cannot:

- ``--dataset``: puts the DVC objects of two dataset versions into the dataset bucket with the storage root keys, saves
  the dataset repository record, and prints the listing hash of each version;
- ``--lose TASK_ID NAME``: deletes the stored object of one artifact from its bucket, so that the export finds the
  index row but not the object (a missing object);
- ``--vector TASK_ID``: adds two vector events of three elements to a run (the SDK has no way to send them);
- ``--counts``: the number and a digest of the documents of every MongoDB collection, and the number of events in
  Elasticsearch, to prove that an export changes nothing (not even an update);
- ``--cleanup``: removes the dataset repository record and the DVC objects ``--dataset`` made.

It uses the server's own connections. It prints one JSON line.
"""

import hashlib
import json
import sys
from datetime import datetime

from mongoengine.connection import get_db

from apiserver.bll import datachunks
from apiserver.bll.event.event_common import EventType, get_index_name
from apiserver.database.defs import Database
from apiserver.database import db
from apiserver.database.model.company import Company
from apiserver.database.model.datachunk import Datachunk
from apiserver.database.model.repository import Repository
from apiserver.es_factory import es_factory

PATH = "team/export-ds"
VERSIONS = {
    "c1": {"a.txt": b"alpha\n", "b.txt": b"beta\n", "sub/c.txt": b"gamma\n"},
    "c2": {"a.txt": b"alpha\n", "b.txt": b"beta\n", "sub/c.txt": b"delta\n", "copy.txt": b"alpha\n"},
}


def _key(prefix: str, md5: str, directory: bool = False) -> str:
    return f"{prefix}/files/md5/{md5[:2]}/{md5[2:]}{'.dir' if directory else ''}"


def dataset(company: str) -> dict:
    s3 = datachunks._internal()
    prefix = f"{company}/{PATH}"
    hashes = {}
    for commit, files in VERSIONS.items():
        listing = []
        for relpath, body in files.items():
            md5 = hashlib.md5(body).hexdigest()
            s3.put_object(Bucket="dataset", Key=_key(prefix, md5), Body=body)
            listing.append({"md5": md5, "relpath": relpath})
        text = json.dumps(listing).encode()
        md5 = hashlib.md5(text).hexdigest()
        s3.put_object(Bucket="dataset", Key=_key(prefix, md5, True), Body=text)
        hashes[commit] = f"{md5}.dir"
    Repository(
        id="e2e-export-ds",
        company=company,
        key=f"github.com/{PATH}",
        host="github.com",
        path=PATH,
        name="export-ds",
        reference="export-ds",
        roles=["dataset"],
        owner="e2e-admin",
    ).save()
    return {"hashes": hashes, "prefix": prefix}


def lose(company: str, task_id: str, name: str) -> dict:
    chunk = Datachunk.objects(company=company, task=task_id, name__contains=f"/artifacts/{name}/").first()
    datachunks._internal().delete_object(Bucket=chunk.bucket, Key=chunk.key)
    return {"bucket": chunk.bucket, "key": chunk.key}


def vector(company: str, task_id: str) -> dict:
    es = es_factory.connect("events")
    index = get_index_name(company, EventType.metrics_vector.value)
    now = int(datetime.utcnow().timestamp() * 1000)
    for iteration in range(2):
        es.index(
            index=index,
            refresh=True,
            document={
                "task": task_id,
                "iter": iteration,
                "metric": "vec",
                "variant": "v",
                "value": [1.0 + iteration, 2.0, 3.0],
                "timestamp": now + iteration,
                "type": "training_stats_vector",
            },
        )
    return {"index": index}


def counts(company: str) -> dict:
    database = get_db(Database.backend)
    result = {}
    for name in sorted(database.list_collection_names()):
        # the count and a digest of every document: an export that only updates a document changes the digest
        digest = hashlib.sha256()
        for document in database[name].find({}).sort("_id"):
            digest.update(json.dumps(document, default=str, sort_keys=True).encode())
        result[name] = [database[name].count_documents({}), digest.hexdigest()]
    es = es_factory.connect("events")
    result["events"] = es.count(index="events-*")["count"]
    return {"counts": result}


def cleanup(company: str) -> dict:
    s3 = datachunks._internal()
    prefix = f"{company}/{PATH}"
    for files in VERSIONS.values():
        listing = []
        for relpath, body in files.items():
            md5 = hashlib.md5(body).hexdigest()
            s3.delete_object(Bucket="dataset", Key=_key(prefix, md5))
            listing.append({"md5": md5, "relpath": relpath})
        s3.delete_object(
            Bucket="dataset", Key=_key(prefix, hashlib.md5(json.dumps(listing).encode()).hexdigest(), True)
        )
    Repository.objects(company=company, id="e2e-export-ds").delete()
    return {}


def main() -> None:
    db.initialize()
    company = Company.objects().first().id
    if sys.argv[1] == "--dataset":
        result = dataset(company)
    elif sys.argv[1] == "--lose":
        result = lose(company, sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "--counts":
        result = counts(company)
    elif sys.argv[1] == "--cleanup":
        result = cleanup(company)
    elif sys.argv[1] == "--vector":
        result = vector(company, sys.argv[2])
    else:
        raise SystemExit("unknown mode")
    result["company"] = company
    print(json.dumps(result))


main()
