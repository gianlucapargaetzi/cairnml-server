"""Error classes of the export. Callers record an integrity error as a skipped item and stop on unreachable stores."""


class ExportIntegrityError(Exception):
    """An object's bytes differ from the size or hash announced for it."""


class DatastoreUnreachable(Exception):
    """MongoDB, Elasticsearch or object storage cannot be reached, or refuses the export's own credentials."""
