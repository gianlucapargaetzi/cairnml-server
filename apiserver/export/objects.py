"""The protocol of the object storage the export reads datachunks and DVC objects from."""

from typing import BinaryIO, Protocol


class ObjectReader(Protocol):
    """Reads objects by bucket and key."""

    def size(self, bucket: str, key: str) -> int:
        """The length of the object in bytes."""

    def open(self, bucket: str, key: str) -> BinaryIO:
        """A binary stream of the object's bytes."""

    def exists(self, bucket: str, key: str) -> bool:
        """True when the object is there."""
