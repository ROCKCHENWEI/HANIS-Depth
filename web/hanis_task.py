# [INPUT]: 原文件、任务选项与模型指纹。
# [OUTPUT]: 可恢复的任务记录、取消信号和单写者保护。
# [POS]: HANIS 桌面与命令行共享的文件状态。
# [PROTOCOL]: Update this header on change, then check AGENTS.md

from contextlib import contextmanager
from hashlib import file_digest
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


class Cancelled(Exception):
    pass


def fingerprint(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    with NamedTemporaryFile(dir=path.parent, prefix=".pending-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write((json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def project_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a+b", buffering=0) as stream:
        if not stream.seek(0, 2):
            stream.write(b"0")
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            acquire = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            release = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            acquire = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            release = lambda: fcntl.flock(stream, fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as error:
            raise RuntimeError("此任务正在另一个进程中运行") from error
        try:
            yield
        finally:
            stream.seek(0)
            release()


class Job:
    VERSION = 1

    def __init__(self, root, record):
        self.root = Path(root)
        self.record = record

    @classmethod
    def load(cls, root):
        root = Path(root).resolve()
        record = json.loads((root / "job.json").read_text(encoding="utf-8"))
        if record.get("version") != cls.VERSION or record.get("kind") not in ("photo", "video"):
            raise ValueError("无法读取此版本的 HANIS 任务")
        return cls(root, record)

    @classmethod
    def open(cls, root, source, kind, options, models):
        root, source = Path(root).resolve(), Path(source).resolve(strict=True)
        if not source.is_file():
            raise ValueError("请选择一个图片或视频文件")
        signature = {
            "input": str(source), "input_sha256": fingerprint(source),
            "kind": kind, "options": options, "models": models,
        }
        if (root / "job.json").exists():
            job = cls.load(root)
            if any(job.record.get(key) != value for key, value in signature.items()):
                raise ValueError("任务的原件指纹、模型或设置有变化，请选择新的任务目录")
            return job
        root.mkdir(parents=True, exist_ok=True)
        if any(path.name != ".lock" and path.name != ".cancel" for path in root.iterdir()):
            raise ValueError("请选择空的任务目录，或打开已存在的 HANIS 任务")
        job = cls(root, {"version": cls.VERSION, **signature, "state": "waiting", "outputs": {}})
        job.save()
        return job

    @property
    def source(self):
        return Path(self.record["input"])

    def save(self, **values):
        self.record.update(values)
        write_json(self.root / "job.json", self.record)

    def cancelled(self):
        if (self.root / ".cancel").exists():
            raise Cancelled("已取消，可从已提交结果续算")
