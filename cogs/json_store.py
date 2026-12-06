import copy
import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_PATH_LOCKS = {}
_PATH_LOCKS_GUARD = threading.Lock()


class JsonDocumentStore:
    def __init__(self, path, defaults):
        self.path = str(path)
        self.defaults = copy.deepcopy(defaults)
        self.closed = False
        self._memory = copy.deepcopy(defaults) if self.path == ":memory:" else None
        if self._memory is None:
            self.file_path = Path(self.path).expanduser().resolve()
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            lock_key = str(self.file_path)
        else:
            self.file_path = None
            lock_key = f"memory:{id(self)}"
        with _PATH_LOCKS_GUARD:
            self._thread_lock = _PATH_LOCKS.setdefault(lock_key, threading.RLock())

    @contextmanager
    def document(self, write=False):
        if self.closed:
            raise RuntimeError("The JSON store is closed.")
        with self._thread_lock:
            if self._memory is not None:
                document = copy.deepcopy(self._memory)
                self._apply_defaults(document)
                yield document
                if write:
                    self._memory = document
                return
            with self._process_lock():
                document = self._read()
                self._apply_defaults(document)
                yield document
                if write:
                    self._write(document)

    def close(self):
        self.closed = True

    def _apply_defaults(self, document):
        if not isinstance(document, dict):
            raise ValueError(
                f"JSON data in {self.path} must have an object at its root."
            )
        for key, value in self.defaults.items():
            document.setdefault(key, copy.deepcopy(value))

    def _read(self):
        try:
            with self.file_path.open("r", encoding="utf-8") as source:
                document = json.load(source)
        except FileNotFoundError:
            document = copy.deepcopy(self.defaults)
        except json.JSONDecodeError as error:
            raise ValueError(f"JSON data in {self.path} is invalid.") from error
        if not isinstance(document, dict):
            raise ValueError(
                f"JSON data in {self.path} must have an object at its root."
            )
        return document

    def _write(self, document):
        descriptor, temporary_path = tempfile.mkstemp(
            prefix=f".{self.file_path.name}.", suffix=".tmp", dir=self.file_path.parent
        )
        try:
            with os.fdopen(
                descriptor, "w", encoding="utf-8", newline="\n"
            ) as destination:
                json.dump(
                    document, destination, ensure_ascii=False, separators=(",", ":")
                )
                destination.write("\n")
                destination.flush()
                os.fsync(destination.fileno())
            os.replace(temporary_path, self.file_path)
        except BaseException:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
            raise

    @contextmanager
    def _process_lock(self):
        lock_path = self.file_path.with_name(f"{self.file_path.name}.lock")
        with lock_path.open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                while True:
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
