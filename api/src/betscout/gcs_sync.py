"""Generation-guarded persistence of local state to the GCS data bucket.

GCS FUSE cannot express write preconditions, so a draining Cloud Run revision could overwrite a
newer database. Uploads therefore go through the JSON API with `ifGenerationMatch`, and every object
records the boot time (`writer-epoch`) of the instance that wrote it:

* an instance never overwrites an object written by a later-booted instance;
* an object written without a `writer-epoch` (manual `gcloud storage cp`) after our last sync is
  adopted into local state rather than overwritten;
* one dated copy of the database is kept under `backups/` per day.

Usage: `python -m betscout.gcs_sync hydrate|flush`. No-op unless `GCS_DATA_BUCKET` is set.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SYNC_FILES = (
    "betscout.db",
    "recommendations.json",
    "webapp_settings.json",
    "best_bets.json",
    "best_bets.csv",
    "dashboard.html",
)
DB_NAME = "betscout.db"
STATE_FILE = ".gcs_sync_state.json"


class PreconditionFailed(Exception):
    """The remote object changed between stat and write."""


@dataclass
class RemoteObject:
    generation: int
    writer_epoch: float | None
    created_epoch: float


class GcsBucket:
    """Minimal GCS JSON API client using the Cloud Run metadata-server token."""

    api = "https://storage.googleapis.com/storage/v1/b"
    upload_api = "https://storage.googleapis.com/upload/storage/v1/b"

    def __init__(self, bucket: str) -> None:
        self.bucket = bucket
        self._token: tuple[str, float] | None = None

    def _auth(self) -> str:
        if not self._token or self._token[1] < time.time() + 60:
            req = urllib.request.Request(
                "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
                headers={"Metadata-Flavor": "Google"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.load(resp)
            self._token = (data["access_token"], time.time() + float(data.get("expires_in", 300)))
        return f"Bearer {self._token[0]}"

    def _open(self, url: str, method: str = "GET", data: Any = None, headers: dict[str, str] | None = None):
        req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": self._auth(), **(headers or {})})
        try:
            return urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as exc:
            if exc.code == 412:
                raise PreconditionFailed(url.split("?")[0]) from exc
            raise

    def _object_url(self, name: str) -> str:
        return f"{self.api}/{self.bucket}/o/{urllib.parse.quote(name, safe='')}"

    def stat(self, name: str) -> RemoteObject | None:
        try:
            with self._open(self._object_url(name)) as resp:
                meta = json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        epoch = (meta.get("metadata") or {}).get("writer-epoch")
        created = datetime.fromisoformat(meta["timeCreated"].replace("Z", "+00:00")).timestamp()
        return RemoteObject(int(meta["generation"]), float(epoch) if epoch else None, created)

    def download(self, name: str, generation: int, dest: Path) -> None:
        with self._open(f"{self._object_url(name)}?alt=media&generation={generation}") as resp, dest.open("wb") as out:
            while chunk := resp.read(1024 * 1024):
                out.write(chunk)

    def upload(self, name: str, src: Path, if_generation: int, writer_epoch: float) -> int:
        payload = src.read_bytes()
        query = urllib.parse.urlencode({"uploadType": "resumable", "ifGenerationMatch": if_generation})
        body = json.dumps({"name": name, "metadata": {"writer-epoch": f"{writer_epoch:.3f}"}}).encode()
        with self._open(
            f"{self.upload_api}/{self.bucket}/o?{query}",
            method="POST",
            data=body,
            headers={"Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Length": str(len(payload))},
        ) as resp:
            session = resp.headers["Location"]
        with self._open(session, method="PUT", data=payload, headers={"Content-Type": "application/octet-stream"}) as resp:
            return int(json.load(resp)["generation"])

    def copy_if_absent(self, src: str, dst: str) -> bool:
        url = (
            f"{self._object_url(src)}/rewriteTo/b/{self.bucket}/o/{urllib.parse.quote(dst, safe='')}"
            "?ifGenerationMatch=0"
        )
        token = None
        try:
            while True:
                suffix = f"&rewriteToken={urllib.parse.quote(token)}" if token else ""
                with self._open(url + suffix, method="POST", data=b"") as resp:
                    result = json.load(resp)
                if result.get("done"):
                    return True
                token = result["rewriteToken"]
        except PreconditionFailed:
            return False


def _signature(path: Path) -> list[int]:
    sig: list[int] = []
    # Uncheckpointed writes live in the WAL file, so it is part of the database's change signature.
    for p in (path, path.with_name(path.name + "-wal")):
        if p.exists():
            st = p.stat()
            sig += [st.st_size, st.st_mtime_ns]
    return sig


def _log(message: str) -> None:
    print(f"[gcs_sync] {message}", file=sys.stderr, flush=True)


class Syncer:
    def __init__(self, store: Any, data_dir: Path, epoch: float) -> None:
        self.store = store
        self.data_dir = data_dir
        self.epoch = epoch

    @contextmanager
    def _locked(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with (self.data_dir / ".gcs_sync.lock").open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def _load_state(self) -> dict[str, Any]:
        try:
            return json.loads((self.data_dir / STATE_FILE).read_text())
        except (OSError, ValueError):
            return {}

    def _save_state(self, state: dict[str, Any]) -> None:
        tmp = self.data_dir / (STATE_FILE + ".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(self.data_dir / STATE_FILE)

    def _restore(self, name: str, generation: int) -> None:
        target = self.data_dir / name
        tmp = self.data_dir / f".{name}.download.tmp"
        try:
            self.store.download(name, generation, tmp)
            if name != DB_NAME:
                tmp.replace(target)
                return
            src = sqlite3.connect(tmp)
            try:
                if src.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("downloaded database failed quick_check")
                # Online backup is safe while the web server holds connections to the live database.
                dst = sqlite3.connect(target, timeout=30.0)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
        finally:
            tmp.unlink(missing_ok=True)

    def hydrate(self) -> int:
        restored = 0
        with self._locked():
            state = self._load_state()
            for name in SYNC_FILES:
                remote = self.store.stat(name)
                if remote is None:
                    continue
                self._restore(name, remote.generation)
                state[name] = {"generation": remote.generation, "signature": _signature(self.data_dir / name)}
                restored += 1
            self._save_state(state)
        return restored

    def _snapshot(self, name: str) -> Path:
        path = self.data_dir / name
        if name != DB_NAME:
            return path
        snap = self.data_dir / ".betscout.db.upload.tmp"
        snap.unlink(missing_ok=True)
        src = sqlite3.connect(path, timeout=30.0)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return snap

    def _flush_one(self, name: str, state: dict[str, Any]) -> str:
        path = self.data_dir / name
        if not path.is_file():
            return "missing"
        entry = state.get(name) or {}
        remote = self.store.stat(name)
        if remote and remote.generation != entry.get("generation"):
            if remote.writer_epoch is not None:
                if remote.writer_epoch > self.epoch:
                    _log(f"{name}: a newer instance owns this object; not writing")
                    return "stale"
            elif entry or remote.created_epoch >= self.epoch:
                _log(f"{name}: external upload detected; adopting it instead of overwriting")
                self._restore(name, remote.generation)
                state[name] = {"generation": remote.generation, "signature": _signature(path)}
                return "adopted"
        elif remote and _signature(path) == entry.get("signature"):
            return "unchanged"

        signature = _signature(path)
        snap = self._snapshot(name)
        try:
            generation = self.store.upload(name, snap, remote.generation if remote else 0, self.epoch)
        except PreconditionFailed:
            _log(f"{name}: concurrent write, retrying next cycle")
            return "conflict"
        finally:
            if snap != path:
                snap.unlink(missing_ok=True)
        state[name] = {"generation": generation, "signature": signature}
        return "uploaded"

    def flush(self) -> dict[str, str]:
        results: dict[str, str] = {}
        with self._locked():
            state = self._load_state()
            for name in SYNC_FILES:
                try:
                    results[name] = self._flush_one(name, state)
                except Exception as exc:  # one failing file must not block the others
                    _log(f"{name}: {type(exc).__name__}: {exc}")
                    results[name] = "error"
                self._save_state(state)
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if results.get(DB_NAME) in ("uploaded", "unchanged") and state.get("backup_day") != today:
                try:
                    self.store.copy_if_absent(DB_NAME, f"backups/betscout-{today}.db")
                    state["backup_day"] = today
                    self._save_state(state)
                except Exception as exc:
                    _log(f"daily backup failed: {type(exc).__name__}: {exc}")
        return results


def syncer_from_env(data_dir: Path | None = None) -> Syncer | None:
    bucket = (os.environ.get("GCS_DATA_BUCKET") or "").strip()
    if not bucket:
        return None
    data_dir = data_dir or Path(os.environ.get("BETSCOUT_DATA_DIR") or "/app/data")
    epoch = float(os.environ.get("BETSCOUT_WRITER_EPOCH") or time.time())
    return Syncer(GcsBucket(bucket), data_dir, epoch)


def main(argv: list[str] | None = None) -> int:
    command = (argv or sys.argv[1:] or ["flush"])[0]
    syncer = syncer_from_env()
    if syncer is None:
        _log("GCS_DATA_BUCKET not set")
        return 2
    if command == "hydrate":
        _log(f"hydrated {syncer.hydrate()} files")
    elif command == "flush":
        results = syncer.flush()
        return 1 if "error" in results.values() else 0
    else:
        _log(f"unknown command {command!r}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
