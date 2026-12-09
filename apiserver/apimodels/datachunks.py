from jsonmodels.fields import IntField, StringField
from jsonmodels.models import Base

from apiserver.apimodels import ListField


class PrepareUploadRequest(Base):
    task = StringField(required=True)
    """ The task the data belongs to. A job token must name its own task. """
    kind = StringField(required=True)
    """ artifact, dataset, model or debug """
    name = StringField(required=True)
    """ Object name within the task, e.g. "weights/model.pt" """
    size = IntField(required=True)
    sha256 = StringField(required=True)
    """ Hex digest of the bytes. Required: the commit compares the stored object with it. """
    content_type = StringField(default="")


class CommitRequest(Base):
    id = StringField(required=True)
    parts = ListField([dict])
    """ Multipart uploads only: [{number, etag}] for every part, as the part uploads returned them """


class PreparePartRequest(Base):
    id = StringField(required=True)
    part = IntField(required=True)
    """ 1-based part number """


class PrepareDownloadRequest(Base):
    id = StringField()
    """ Either the datachunk id, or task, kind and name (the newest stored object with that name) """
    task = StringField()
    kind = StringField()
    name = StringField()


class DeleteRequest(Base):
    id = StringField()
    """ Either the datachunk id, or task, kind and name (every record with that name) """
    task = StringField()
    kind = StringField()
    name = StringField()


class DatasetCredentialsRequest(Base):
    repository = StringField()
    """ owner/name of the dataset repository on github.com: what clients wrote before the address; give this or the address """
    address = StringField()
    """ the full address of the dataset repository, on any host, in any spelling (https, ssh, with or without .git); wins over repository """
    level = StringField(required=True)
    """ read, or read_write (the owner or an admin only) """
