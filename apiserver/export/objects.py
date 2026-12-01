"""The protocol of the object storage the export reads datachunks and DVC objects from, and its S3 implementation."""

from typing import Any, BinaryIO, Protocol

from botocore.exceptions import BotoCoreError, ClientError

from apiserver.export.errors import DatastoreUnreachable

MISSING_CODES = ("404", "NoSuchKey")


class ObjectReader(Protocol):
    """Reads objects by bucket and key."""

    def size(self, bucket: str, key: str) -> int:
        """The length of the object in bytes."""

    def open(self, bucket: str, key: str) -> BinaryIO:
        """A binary stream of the object's bytes."""

    def exists(self, bucket: str, key: str) -> bool:
        """True when the object is there."""


def _is_missing(exc: ClientError) -> bool:
    """True when S3 says the key is not there (only meaningful after check_buckets)."""
    return exc.response.get("Error", {}).get("Code", "") in MISSING_CODES


def _failure(exc: Exception, bucket: str, key: str) -> Exception:
    """A missing key is a skip (FileNotFoundError); every other failure is fatal for the export."""
    if isinstance(exc, ClientError) and _is_missing(exc):
        return FileNotFoundError(f"{bucket}/{key}")
    return DatastoreUnreachable(f"object storage failed for {bucket}/{key}: {exc}")


class _Body:
    """The body of a GET: reading it maps a failure in the middle of the stream to DatastoreUnreachable."""

    def __init__(self, body: Any, bucket: str, key: str) -> None:
        self._body = body
        self._bucket = bucket
        self._key = key

    def read(self, n: int = -1) -> bytes:
        """The next n bytes of the object (all of them when n is negative)."""
        try:
            return self._body.read() if n is None or n < 0 else self._body.read(n)
        except (BotoCoreError, ClientError) as exc:
            raise DatastoreUnreachable(
                f"object storage failed while reading {self._bucket}/{self._key}: {exc}"
            ) from exc

    def close(self) -> None:
        """Release the connection of the body."""
        self._body.close()


PROBE_KEY = ".cairnml-export-probe"


class S3Reader:
    """Reads objects with a boto3 S3 client. Call check_buckets once before the export reads anything."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def check_buckets(self, names: list[str]) -> None:
        """Raise DatastoreUnreachable naming the first bucket that is missing or refuses the export's credentials.

        The server's storage user may not head or list the artifact, model and debug buckets, so the probe is an object
        request: a key that is not there answers 404 in a bucket that exists, and a missing bucket answers 403.
        """
        for name in names:
            try:
                self._client.head_object(Bucket=name, Key=PROBE_KEY)
            except ClientError as exc:
                if not _is_missing(exc):
                    raise DatastoreUnreachable(f"bucket {name} cannot be read: {exc}") from exc
            except BotoCoreError as exc:
                raise DatastoreUnreachable(f"bucket {name} cannot be read: {exc}") from exc

    def size(self, bucket: str, key: str) -> int:
        """The length of the object in bytes; FileNotFoundError when the key is not there."""
        try:
            head = self._client.head_object(Bucket=bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise _failure(exc, bucket, key) from exc
        return int(head["ContentLength"])

    def exists(self, bucket: str, key: str) -> bool:
        """True when the key is there, False when it is not; DatastoreUnreachable for any other failure."""
        try:
            self._client.head_object(Bucket=bucket, Key=key)
        except ClientError as exc:
            if _is_missing(exc):
                return False
            raise _failure(exc, bucket, key) from exc
        except BotoCoreError as exc:
            raise _failure(exc, bucket, key) from exc
        return True

    def open(self, bucket: str, key: str) -> _Body:
        """A stream of the object's bytes; FileNotFoundError when the key is not there."""
        try:
            response = self._client.get_object(Bucket=bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise _failure(exc, bucket, key) from exc
        return _Body(response["Body"], bucket, key)
