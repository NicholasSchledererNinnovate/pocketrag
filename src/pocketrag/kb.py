"""Knowledge base: named collections of documents, each with its own index file.

The bundled FastAPI docs are the built-in collection. It is read-only and lives in the main
database. Every other collection sits under the KB folder (a Docker volume, so uploads survive
restarts):

    kb/<slug>/meta.json   display name and creation time
    kb/<slug>/files/      the uploaded files, exactly as uploaded
    kb/<slug>/index.db    their chunks, vectors and keyword index (same schema as the main one)

One SQLite file per collection keeps them independent: deleting a collection is deleting a
folder, and a search in one can never return a passage from another.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from .loaders import TEXT_SUFFIXES
from .store import VectorStore

DEFAULT = "fastapi-docs"
GUIDE = "pocketrag-guide"  # the starter collection: how pocketrag works and how to use it
GUIDE_DIR = Path(__file__).parent / "guide"
UPLOAD_SUFFIXES = TEXT_SUFFIXES | {".pdf"}
MAX_UPLOAD = 10 * 1024 * 1024
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:36] or "collection"


@dataclass
class Collection:
    slug: str
    name: str
    files_dir: Path
    db_path: Path
    builtin: bool = False
    created: float = 0.0


class KnowledgeBase:
    def __init__(self, root: Path, default_files: Path, default_store: VectorStore) -> None:
        self.root = Path(root)
        self._default = Collection(
            DEFAULT,
            "FastAPI docs (bundled)",
            Path(default_files),
            Path(getattr(default_store, "path", "")),
            builtin=True,
        )
        self._stores: dict[str, VectorStore] = {DEFAULT: default_store}

    # -- collections -------------------------------------------------------------------
    def all(self) -> list[Collection]:
        found = []
        if self.root.is_dir():
            found = [c for d in sorted(self.root.iterdir()) if (c := self._load(d.name))]
        return [self._default, *found]

    def _load(self, slug: str) -> Collection | None:
        d = self.root / slug
        if not _SLUG.match(slug) or not (d / "meta.json").is_file():
            return None
        meta = json.loads((d / "meta.json").read_text())
        return Collection(
            slug,
            meta.get("name", slug),
            d / "files",
            d / "index.db",
            created=meta.get("created", 0.0),
        )

    def get(self, slug: str) -> Collection:
        if slug == DEFAULT:
            return self._default
        c = self._load(slug)
        if c is None:
            raise KeyError(slug)
        return c

    def create(self, name: str) -> Collection:
        name = " ".join(name.split())[:60] or "Untitled"
        base = slugify(name)
        slug, i = base, 2
        while slug == DEFAULT or (self.root / slug).exists():
            slug, i = f"{base}-{i}", i + 1
        d = self.root / slug
        (d / "files").mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps({"name": name, "created": time.time()}))
        return self.get(slug)

    def seed(self, slug: str, name: str, source: Path) -> bool:
        """Create a collection from bundled files, or bring its copies of them up to date.

        Files a user added to the collection are left alone. True when anything changed.
        """
        d = self.root / slug
        if not (d / "meta.json").is_file():
            (d / "files").mkdir(parents=True, exist_ok=True)
            meta = {"name": name, "created": time.time(), "starter": True}
            (d / "meta.json").write_text(json.dumps(meta))
        changed = False
        for src in sorted(Path(source).glob("*.md")):
            dst = d / "files" / src.name
            if not dst.is_file() or dst.read_bytes() != src.read_bytes():
                shutil.copyfile(src, dst)
                changed = True
        return changed

    def default(self) -> str:
        """The collection a new visitor starts on: the guide once it has been indexed."""
        guide = self.root / GUIDE / "index.db"
        return GUIDE if guide.is_file() and guide.stat().st_size > 0 else DEFAULT

    def delete(self, slug: str) -> None:
        c = self.get(slug)
        if c.builtin:
            raise PermissionError("The bundled collection can't be deleted.")
        store = self._stores.pop(slug, None)
        if store is not None:
            store.db.close()
        shutil.rmtree(self.root / slug)

    def store(self, slug: str) -> VectorStore:
        if slug not in self._stores:
            self._stores[slug] = VectorStore(self.get(slug).db_path)
        return self._stores[slug]

    # -- files -------------------------------------------------------------------------
    def files(self, slug: str) -> list[dict]:
        c, store = self.get(slug), self.store(slug)
        counts = dict(store.db.execute("SELECT source, COUNT(*) FROM chunks GROUP BY source"))
        out = []
        if c.files_dir.is_dir():
            for p in sorted(c.files_dir.rglob("*")):
                if p.is_file() and p.suffix.lower() in UPLOAD_SUFFIXES:
                    rel = str(p.relative_to(c.files_dir))
                    st = p.stat()
                    out.append(
                        {
                            "name": rel,
                            "bytes": st.st_size,
                            "modified": st.st_mtime,
                            "chunks": counts.get(rel, 0),
                            "indexed": rel in counts,
                        }
                    )
        return out

    def chunks(self, slug: str, source: str) -> list[dict]:
        rows = (
            self.store(slug)
            .db.execute(
                "SELECT id, ordinal, heading, text FROM chunks WHERE source=? ORDER BY ordinal",
                (source,),
            )
            .fetchall()
        )
        return [
            {"id": i, "ordinal": o, "heading": h, "text": t, "words": len(t.split())}
            for i, o, h, t in rows
        ]

    def save(self, slug: str, filename: str, data: bytes) -> str:
        c = self.get(slug)
        if c.builtin:
            raise PermissionError(
                "The bundled collection is read-only. Create your own collection to upload files."
            )
        name = Path(filename.replace("\\", "/")).name.strip()
        if not name or name.startswith("."):
            raise ValueError("The file needs a name.")
        if Path(name).suffix.lower() not in UPLOAD_SUFFIXES:
            raise ValueError("Unsupported file type. Use " + ", ".join(sorted(UPLOAD_SUFFIXES)))
        if not data:
            raise ValueError("The file is empty.")
        if len(data) > MAX_UPLOAD:
            raise ValueError("The file is larger than 10 MB.")
        c.files_dir.mkdir(parents=True, exist_ok=True)
        (c.files_dir / name).write_bytes(data)
        return name

    def remove(self, slug: str, filename: str) -> None:
        c = self.get(slug)
        if c.builtin:
            raise PermissionError("The bundled collection is read-only.")
        p = c.files_dir / Path(filename).name
        if not p.is_file():
            raise KeyError(filename)
        p.unlink()
