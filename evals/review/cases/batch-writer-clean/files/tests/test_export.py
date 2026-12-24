import pytest

from export.job import run
from export.writer import BatchWriter


class ListSink:
    def __init__(self):
        self.batches = []
        self.closed = False

    def send(self, rows):
        assert not self.closed
        self.batches.append(list(rows))

    def close(self):
        self.closed = True


def rows(n):
    return [{"id": i} for i in range(n)]


def test_rows_are_sent_in_batches():
    sink = ListSink()
    with BatchWriter(sink, batch_size=2) as out:
        for row in rows(4):
            out.write(row)
    assert sink.batches == [rows(4)[:2], rows(4)[2:]]
    assert out.rows_sent == 4
    assert sink.closed


def test_close_sends_a_partial_batch():
    sink = ListSink()
    out = BatchWriter(sink, batch_size=2)
    for row in rows(3):
        out.write(row)
    out.close()
    assert sink.batches == [rows(3)[:2], rows(3)[2:]]
    assert out.rows_sent == 3
    assert sink.closed


def test_leaving_the_block_sends_a_partial_batch():
    sink = ListSink()
    with BatchWriter(sink, batch_size=2) as out:
        for row in rows(3):
            out.write(row)
    assert sink.batches == [rows(3)[:2], rows(3)[2:]]
    assert out.rows_sent == 3
    assert sink.closed


def test_nothing_written_sends_nothing():
    sink = ListSink()
    BatchWriter(sink).close()
    assert sink.batches == []
    assert sink.closed


def test_batch_size_must_be_positive():
    with pytest.raises(ValueError, match="at least 1"):
        BatchWriter(ListSink(), batch_size=0)


def test_inactive_customers_are_left_out():
    customers = [
        {"id": 1, "email": "a@example.test", "active": True},
        {"id": 2, "email": "b@example.test", "active": False},
        {"id": 3, "email": "c@example.test", "active": True},
    ]
    sink = ListSink()
    assert run(customers, sink, batch_size=5) == 2
    assert sink.batches == [
        [{"id": 1, "email": "a@example.test"}, {"id": 3, "email": "c@example.test"}]
    ]
    assert sink.closed
