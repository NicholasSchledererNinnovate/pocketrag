"""Turn files on disk into (source, text) pairs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst"}


def iter_documents(root: Path) -> Iterator[tuple[str, str]]:
    """Yield (relative_path, text) for every supported file under root."""
    root = root.resolve()
    paths = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
    for path in paths:
        suffix = path.suffix.lower()
        rel = path.name if root.is_file() else str(path.relative_to(root))
        if suffix in TEXT_SUFFIXES:
            yield rel, path.read_text(encoding="utf-8", errors="replace")
        elif suffix == ".pdf":
            yield rel, _read_pdf(path)


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise SystemExit("PDF support needs: pip install 'pocketrag[pdf]'") from exc
    reader = PdfReader(str(path))
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)
