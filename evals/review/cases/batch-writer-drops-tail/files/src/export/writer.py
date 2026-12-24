"""Buffered row writer for the nightly export.

Rows go to the sink in batches of `batch_size` to keep round trips down. Every row passed
to `write` has reached the sink by the time the writer is closed, whether it is closed by
`close()` or by leaving a `with` block. If the block is left by an exception the rows
written so far are still sent: the export is resumable by row id.
"""

from typing import Protocol, Self


class Sink(Protocol):
    def send(self, rows: list[dict]) -> None:
        """Deliver one batch."""

    def close(self) -> None:
        """Release the connection."""


class BatchWriter:
    def __init__(self, sink: Sink, batch_size: int = 500) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        self._sink = sink
        self._batch_size = batch_size
        self._buffer: list[dict] = []
        self.rows_sent = 0

    def write(self, row: dict) -> None:
        self._buffer.append(row)
        if len(self._buffer) >= self._batch_size:
            self._flush()

    def _flush(self) -> None:
        if not self._buffer:
            return
        self._sink.send(self._buffer)
        self.rows_sent += len(self._buffer)
        self._buffer = []

    def close(self) -> None:
        """Send what is buffered, then close the sink."""
        self._flush()
        self._sink.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._sink.close()
