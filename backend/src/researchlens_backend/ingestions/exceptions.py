"""Errors raised by the source API clients."""


class PaginationError(RuntimeError):
    """A paginated source did not advance, so retrieval cannot continue."""
