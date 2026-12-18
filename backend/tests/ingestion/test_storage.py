from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

import pytest

from app.ingestion.contracts import ContentKind
from app.ingestion.storage import LocalRawStorage


def test_archival_exact_bytes_race_dedup_and_metadata(tmp_path):
    body = b"<!doctype html>\r\n<html>\xff</html>"
    digest = sha256(body).hexdigest()
    storage = LocalRawStorage(tmp_path)
    with ThreadPoolExecutor(2) as workers:
        saved = list(workers.map(lambda _: storage.save(ContentKind.HTML, body, digest), range(2)))
    assert [item.existed for item in saved].count(False) == 1
    assert saved[0].reference == saved[1].reference
    assert storage.read(saved[0].reference) == body
    assert storage.metadata(saved[0].reference) == (ContentKind.HTML, digest, len(body))
    assert len(list(tmp_path.rglob("*.html"))) == 1


def test_archive_rejects_traversal_symlinks_and_bad_checksum(tmp_path):
    storage = LocalRawStorage(tmp_path / "archive")
    with pytest.raises(ValueError):
        storage.read("../escape")
    data = b"%PDF-1.7"
    digest = sha256(data).hexdigest()
    with pytest.raises(ValueError):
        storage.save(ContentKind.PDF, data, "a" * 64)
    storage.root.mkdir()
    (storage.root / "pdf").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError):
        storage.save(ContentKind.PDF, data, digest)


def test_failed_atomic_publication_cleans_up_temporary_file(tmp_path, monkeypatch):
    import os

    def disk_failure(*args):
        raise OSError("synthetic storage error")

    monkeypatch.setattr(os, "link", disk_failure)
    storage = LocalRawStorage(tmp_path)
    content = b"<!doctype html><html>Fixture</html>"
    with pytest.raises(OSError, match="synthetic storage error"):
        storage.save(ContentKind.HTML, content, sha256(content).hexdigest())
    assert not any(path.is_file() for path in tmp_path.rglob("*"))
