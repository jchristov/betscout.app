import json
import sqlite3
import time
from pathlib import Path

from betscout.gcs_sync import PreconditionFailed, RemoteObject, Syncer


class FakeBucket:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, RemoteObject]] = {}
        self.generation = 0

    def stat(self, name):
        return self.objects[name][1] if name in self.objects else None

    def download(self, name, generation, dest: Path):
        dest.write_bytes(self.objects[name][0])

    def put(self, name, data, epoch):
        self.generation += 1
        self.objects[name] = (data, RemoteObject(self.generation, epoch, time.time()))
        return self.generation

    def upload(self, name, src: Path, if_generation, writer_epoch):
        current = self.objects[name][1].generation if name in self.objects else 0
        if current != if_generation:
            raise PreconditionFailed(name)
        return self.put(name, src.read_bytes(), writer_epoch)

    def copy_if_absent(self, src, dst):
        if dst in self.objects:
            return False
        self.put(dst, self.objects[src][0], None)
        return True


def _db(path: Path, value: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
    conn.execute("DELETE FROM t")
    conn.execute("INSERT INTO t VALUES (?)", (value,))
    conn.commit()
    conn.close()


def _read(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT v FROM t").fetchone()[0]
    finally:
        conn.close()


def _remote_value(bucket: FakeBucket, tmp_path: Path) -> str:
    out = tmp_path / "remote.db"
    out.write_bytes(bucket.objects["betscout.db"][0])
    return _read(out)


def test_draining_instance_cannot_overwrite_newer_writer(tmp_path: Path):
    bucket = FakeBucket()
    seed = tmp_path / "seed.db"
    _db(seed, "seed")
    bucket.put("betscout.db", seed.read_bytes(), None)

    old, new = Syncer(bucket, tmp_path / "old", 1000.0), Syncer(bucket, tmp_path / "new", 2000.0)
    old.hydrate()
    new.hydrate()

    # The old revision flushes first during rollover; the newer instance still wins.
    _db(old.data_dir / "betscout.db", "old-write")
    assert old.flush()["betscout.db"] == "uploaded"
    _db(new.data_dir / "betscout.db", "new-write")
    assert new.flush()["betscout.db"] == "uploaded"
    _db(old.data_dir / "betscout.db", "old-again")
    assert old.flush()["betscout.db"] == "stale"
    assert _remote_value(bucket, tmp_path) == "new-write"
    assert any(name.startswith("backups/betscout-") for name in bucket.objects)


def test_manual_upload_is_adopted_and_unchanged_files_are_skipped(tmp_path: Path):
    bucket = FakeBucket()
    syncer = Syncer(bucket, tmp_path / "live", time.time() - 100)
    syncer.data_dir.mkdir()
    _db(syncer.data_dir / "betscout.db", "live")
    (syncer.data_dir / "recommendations.json").write_text(json.dumps({"v": 1}))
    assert syncer.flush()["betscout.db"] == "uploaded"
    assert syncer.flush()["betscout.db"] == "unchanged"

    manual = tmp_path / "manual.db"
    _db(manual, "reconciled")
    bucket.put("betscout.db", manual.read_bytes(), None)
    _db(syncer.data_dir / "betscout.db", "live-2")
    assert syncer.flush()["betscout.db"] == "adopted"
    assert _read(syncer.data_dir / "betscout.db") == "reconciled"
    assert _remote_value(bucket, tmp_path) == "reconciled"
