from exports.job import LOCK_NAME, run_export


class FakeRedis:
    def __init__(self):
        self.keys = {}

    def set(self, key, value, nx=False, px=None):
        if nx and key in self.keys:
            return None
        self.keys[key] = value
        return True

    def eval(self, script, numkeys, key, token):
        if self.keys.get(key) == token:
            del self.keys[key]
            return 1
        return 0


class FakeWarehouse:
    def orders_for(self, day):
        return [{"id": 1, "day": day}, {"id": 2, "day": day}]


class FakeBucket:
    def __init__(self):
        self.written = {}

    def write_lines(self, key, rows):
        self.written[key] = rows


def test_export_writes_the_days_rows_and_releases_the_lock():
    redis, bucket = FakeRedis(), FakeBucket()
    assert run_export(redis, FakeWarehouse(), bucket, "2026-03-01") == 2
    assert list(bucket.written) == ["orders/nightly/2026-03-01.jsonl"]
    assert redis.keys == {}


def test_export_is_skipped_while_another_run_holds_the_lock():
    redis, bucket = FakeRedis(), FakeBucket()
    redis.keys[f"lock:{LOCK_NAME}"] = "someone-else"
    assert run_export(redis, FakeWarehouse(), bucket, "2026-03-01") == 0
    assert bucket.written == {}
    assert redis.keys == {f"lock:{LOCK_NAME}": "someone-else"}
