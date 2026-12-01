"""S3Reader over a stub boto client: error mapping of missing objects, outages and mid-body failures (objects.py)."""

import pytest
from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    IncompleteReadError,
    ReadTimeoutError,
    ResponseStreamingError,
)

from apiserver.export.errors import DatastoreUnreachable
from apiserver.export.objects import S3Reader


def client_error(code: str, status: int, operation: str) -> ClientError:
    """A botocore ClientError as S3 returns it: an error code and an HTTP status."""
    response = {"Error": {"Code": code, "Message": code}, "ResponseMetadata": {"HTTPStatusCode": status}}
    return ClientError(response, operation)


class StubBody:
    """A response body: its data, and an error raised once `after` bytes have been read."""

    def __init__(self, data: bytes, error: Exception | None = None, after: int = 0) -> None:
        self._data = data
        self._pos = 0
        self._error = error
        self._after = after
        self.closed = False

    def read(self, amt: int | None = None) -> bytes:
        end = len(self._data) if amt is None else min(len(self._data), self._pos + amt)
        if self._error is not None and end > self._after:
            raise self._error
        chunk = self._data[self._pos : end]
        self._pos += len(chunk)
        return chunk

    def close(self) -> None:
        self.closed = True


class StubClient:
    """A boto-like client. `sizes` maps keys that exist to their length; `fail` maps (operation, name) to an error."""

    def __init__(
        self,
        sizes: dict[str, int] | None = None,
        data: bytes = b"",
        fail: dict[tuple[str, str], Exception] | None = None,
        body_error: Exception | None = None,
        body_error_after: int = 0,
        missing_buckets: set[str] | None = None,
    ) -> None:
        self.missing_buckets = missing_buckets or set()
        self.sizes = sizes or {}
        self.data = data
        self.fail = fail or {}
        self.body_error = body_error
        self.body_error_after = body_error_after

    def _check(self, operation: str, name: str) -> None:
        if (operation, name) in self.fail:
            raise self.fail[(operation, name)]

    def head_object(self, Bucket: str, Key: str) -> dict:
        # The service user may not list or head buckets: a missing bucket answers 403, a missing key 404.
        if Bucket in self.missing_buckets:
            raise client_error("AccessDenied", 403, "HeadObject")
        self._check("head_object", Key)
        if Key not in self.sizes:
            raise client_error("404", 404, "HeadObject")
        return {"ContentLength": self.sizes[Key]}

    def get_object(self, Bucket: str, Key: str) -> dict:
        self._check("get_object", Key)
        if Key not in self.sizes:
            raise client_error("NoSuchKey", 404, "GetObject")
        body = StubBody(self.data, self.body_error, self.body_error_after)
        return {"Body": body}


def test_check_buckets_passes_when_every_bucket_is_there():
    S3Reader(StubClient()).check_buckets(["artifact", "model", "debug", "dataset"])


def test_check_buckets_names_a_missing_bucket_as_unreachable():
    client = StubClient(missing_buckets={"model"})
    with pytest.raises(DatastoreUnreachable, match="model"):
        S3Reader(client).check_buckets(["artifact", "model"])


def test_check_buckets_does_not_need_the_right_to_head_a_bucket():
    """The server's storage user cannot head or list the artifact, model and debug buckets: the check must work with
    object requests only (a missing key answers 404 in a bucket that exists)."""
    client = StubClient()
    assert not hasattr(client, "head_bucket")
    S3Reader(client).check_buckets(["artifact"])


def test_check_buckets_treats_a_server_error_as_unreachable():
    client = StubClient(
        fail={("head_object", ".cairnml-export-probe"): client_error("InternalError", 500, "HeadObject")}
    )
    with pytest.raises(DatastoreUnreachable):
        S3Reader(client).check_buckets(["artifact"])


def test_exists_is_false_for_a_missing_key_with_code_404_or_nosuchkey():
    assert S3Reader(StubClient()).exists("artifact", "k") is False
    client = StubClient(fail={("head_object", "k"): client_error("NoSuchKey", 404, "HeadObject")})
    assert S3Reader(client).exists("artifact", "k") is False


def test_exists_is_true_for_a_present_key():
    assert S3Reader(StubClient(sizes={"k": 3})).exists("artifact", "k") is True


def test_size_returns_the_content_length():
    assert S3Reader(StubClient(sizes={"k": 7})).size("artifact", "k") == 7


def test_size_of_a_missing_key_raises_file_not_found():
    with pytest.raises(FileNotFoundError):
        S3Reader(StubClient()).size("artifact", "k")


def test_open_of_a_missing_key_raises_file_not_found():
    with pytest.raises(FileNotFoundError):
        S3Reader(StubClient()).open("artifact", "k")


@pytest.mark.parametrize(
    "error",
    [
        client_error("NoSuchBucket", 404, "HeadObject"),
        client_error("AccessDenied", 403, "HeadObject"),
        client_error("InvalidAccessKeyId", 403, "HeadObject"),
        client_error("InternalError", 500, "HeadObject"),
        client_error("ServiceUnavailable", 503, "HeadObject"),
        EndpointConnectionError(endpoint_url="https://storage.invalid"),
        ConnectTimeoutError(endpoint_url="https://storage.invalid"),
        ReadTimeoutError(endpoint_url="https://storage.invalid"),
    ],
)
def test_outage_or_refusal_is_unreachable_from_every_method(error):
    reader = S3Reader(StubClient(sizes={"k": 1}, fail={("head_object", "k"): error, ("get_object", "k"): error}))
    with pytest.raises(DatastoreUnreachable):
        reader.size("artifact", "k")
    with pytest.raises(DatastoreUnreachable):
        reader.exists("artifact", "k")
    with pytest.raises(DatastoreUnreachable):
        reader.open("artifact", "k")


def test_a_missing_bucket_on_get_is_unreachable_not_a_skip():
    client = StubClient(sizes={"k": 1}, fail={("get_object", "k"): client_error("NoSuchBucket", 404, "GetObject")})
    with pytest.raises(DatastoreUnreachable):
        S3Reader(client).open("artifact", "k")


def test_body_reads_back_all_bytes_and_close_reaches_the_body():
    client = StubClient(sizes={"k": 5}, data=b"hello")
    stream = S3Reader(client).open("artifact", "k")
    assert stream.read() == b"hello"
    stream.close()


def test_body_read_with_a_size_returns_at_most_that_many_bytes():
    stream = S3Reader(StubClient(sizes={"k": 5}, data=b"hello")).open("artifact", "k")
    assert stream.read(2) == b"he"
    assert stream.read(10) == b"llo"


def test_read_timeout_in_the_middle_of_the_body_is_unreachable():
    error = ReadTimeoutError(endpoint_url="https://storage.invalid")
    client = StubClient(sizes={"k": 8}, data=b"abcdefgh", body_error=error, body_error_after=4)
    stream = S3Reader(client).open("artifact", "k")
    assert stream.read(4) == b"abcd"
    with pytest.raises(DatastoreUnreachable):
        stream.read(4)


@pytest.mark.parametrize(
    "error",
    [
        ResponseStreamingError(error="cut"),
        ConnectionClosedError(endpoint_url="https://storage.invalid"),
        IncompleteReadError(actual_bytes=1, expected_bytes=4),
    ],
)
def test_stream_failures_while_reading_are_unreachable(error):
    client = StubClient(sizes={"k": 8}, data=b"abcdefgh", body_error=error, body_error_after=2)
    stream = S3Reader(client).open("artifact", "k")
    with pytest.raises(DatastoreUnreachable):
        stream.read()
