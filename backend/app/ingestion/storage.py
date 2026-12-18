"""Content-addressed storage for exact, untrusted response bytes."""
import hashlib
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

from app.ingestion.contracts import ArchiveResult, ContentKind

REFERENCE = re.compile(r"(html|pdf|discovery)/([a-f0-9]{2})/([a-f0-9]{64})\.(html|pdf|xml|txt)")
LAYOUT = {
    ContentKind.HTML: ("html", "html"), ContentKind.PDF: ("pdf", "pdf"),
    ContentKind.XML: ("discovery", "xml"), ContentKind.TEXT: ("discovery", "txt"),
}
KINDS = {extension: kind for kind, (_, extension) in LAYOUT.items()}


class RawStorage(Protocol):
    def save(self, kind: ContentKind, body: bytes, sha256: str) -> ArchiveResult: ...
    def read(self, reference: str) -> bytes: ...
    def exists(self, reference: str) -> bool: ...
    def metadata(self, reference: str) -> tuple[ContentKind, str, int]: ...


class LocalRawStorage:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def _path(self, reference: str) -> tuple[Path, re.Match[str]]:
        match = REFERENCE.fullmatch(reference)
        if not match or not match[3].startswith(match[2]) or LAYOUT[KINDS[match[4]]][0] != match[1]:
            raise ValueError("invalid archive reference")
        path = self.root / reference
        if path.resolve() != path:
            raise OSError("symlinks are unsupported inside the archive")
        return path, match

    def save(self, kind: ContentKind, body: bytes, sha256: str) -> ArchiveResult:
        if hashlib.sha256(body).hexdigest() != sha256:
            raise ValueError("archive checksum mismatch")
        folder, extension = LAYOUT[kind]
        reference = f"{folder}/{sha256[:2]}/{sha256}.{extension}"
        path, _ = self._path(reference)
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.is_file()
        if not existed:
            temporary: Path | None = None
            try:
                with NamedTemporaryFile(dir=path.parent, delete=False) as output:
                    temporary = Path(output.name)
                    output.write(body)
                    output.flush()
                    os.fsync(output.fileno())
                try:
                    os.link(temporary, path)
                    if os.name == "posix":
                        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(directory)
                        finally:
                            os.close(directory)
                except FileExistsError:
                    existed = True
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        if existed and path.read_bytes() != body:
            raise OSError("existing archive file failed integrity validation")
        return ArchiveResult(reference, sha256, kind, len(body), existed)

    def read(self, reference: str) -> bytes:
        path, match = self._path(reference)
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != match[3]:
            raise OSError("archive checksum mismatch")
        return body

    def exists(self, reference: str) -> bool:
        path, _ = self._path(reference)
        return path.is_file()

    def metadata(self, reference: str) -> tuple[ContentKind, str, int]:
        path, match = self._path(reference)
        return KINDS[match[4]], match[3], path.stat().st_size
