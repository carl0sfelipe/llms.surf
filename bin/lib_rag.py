#!/usr/bin/env python3
"""lib_rag.py — local BM25 retrieval over spec, library and docs chunks (Milestone 3, path 1).

Stdlib only: no embeddings service, no network, no new dependency. Nothing
leaves the machine.

Corpus (three sources, each with a stable source tag):
  contract   files listed in the spec's backend_contract.files, read from workdir
  library    specs in the community and local libraries (lib_spec_library);
             quarantine is NEVER read, not even by path
  docs       text files under docs/

Chunking: by lines, at most CHUNK_LINES per chunk, never across files. A chunk
id is `path:start-end` (1-based, inclusive end), so the same file content
always yields the same ids regardless of when it is indexed.

Ranking: Okapi BM25 over lowercase word tokens, k1=1.2, b=0.75. Ties are
broken by chunk id (ascending), so the same corpus and query always produce
the same order. A chunk that matches no query term is never returned.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lib_spec_library import LibraryError, QUARANTINE, community_entries, is_quarantine_path, local_entries  # noqa: E402
from lib_spec_schema import SpecBlueprint, SpecError, load_spec  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent
DOCS_DIR = REPO_ROOT / "docs"
CHUNK_LINES = 20
K1 = 1.2
B = 0.75
AVG_LEN_FLOOR = 1.0
TOKEN = re.compile(r"[A-Za-z0-9_]+")
TEXT_SUFFIXES = (".md", ".txt", ".yaml", ".yml", ".json")
DOC_SKIP_DIRS = ("research", "stories", "go-live")  # narratives and dated records, not guidance


class RagError(RuntimeError):
    """Typed retrieval failure: unreadable source, bad query."""


@dataclass(frozen=True)
class Chunk:
    id: str
    source: str
    text: str
    tokens_est: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float
    rank: int

    def to_dict(self) -> dict[str, Any]:
        return {"rank": self.rank, "score": round(self.score, 4), **self.chunk.to_dict()}


# ---------------------------------------------------------------- tokens

def tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN.findall(text)]


def estimate_tokens(text: str) -> int:
    """chars/4, a documented estimate (see docs/composer.md); never zero for a non-empty chunk."""
    return max(1, math.ceil(len(text) / 4))


# ---------------------------------------------------------------- chunking

def chunk_text(path: str, text: str, source: str) -> list[Chunk]:
    """Split text into line chunks with stable ids `path:start-end`. Empty text yields no chunk."""
    lines = text.splitlines()
    chunks: list[Chunk] = []
    for start in range(0, len(lines), CHUNK_LINES):
        body = lines[start:start + CHUNK_LINES]
        chunk_id = f"{path}:{start + 1}-{start + len(body)}"
        chunks.append(Chunk(id=chunk_id, source=source, text="\n".join(body), tokens_est=estimate_tokens("\n".join(body))))
    return chunks


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RagError(f"cannot read {path.name}: {exc}") from exc


def contract_chunks(spec: SpecBlueprint, workdir: Path) -> list[Chunk]:
    """Chunks of the spec's backend_contract.files that exist in workdir."""
    chunks: list[Chunk] = []
    root = workdir.resolve()
    for rel in spec.backend_contract.files:
        current = (root / rel).resolve()
        # A spec (possibly received through the relay) must never pull files from outside the
        # workdir into a prompt that may go to a remote model: refuse absolute paths and "..".
        if not current.is_relative_to(root):
            raise RagError(f"contract file escapes the workdir: {rel}")
        if current.is_file():
            chunks.extend(chunk_text(rel, _read(current), "contract"))
    return chunks


def library_chunks(root: str | Path | None = None) -> list[Chunk]:
    """Chunks of community + local specs. Quarantine is never read, even if a path is handed in."""
    chunks: list[Chunk] = []
    for entry in [*community_entries(), *local_entries(root)]:
        if entry.source == QUARANTINE or is_quarantine_path(entry.path, root):
            continue
        label = f"library/{entry.source}/{entry.path.name}"
        chunks.extend(chunk_text(label, _read(entry.path), "library"))
    return chunks


def docs_chunks(docs_dir: Path = DOCS_DIR) -> list[Chunk]:
    """Chunks of every text file under docs_dir, except narrative or dated subdirectories."""
    if not docs_dir.is_dir():
        return []
    chunks: list[Chunk] = []
    for path in sorted(p for p in docs_dir.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES):
        rel = path.relative_to(docs_dir)
        if rel.parts and rel.parts[0] in DOC_SKIP_DIRS:
            continue
        chunks.extend(chunk_text(f"docs/{rel.as_posix()}", _read(path), "docs"))
    return chunks


def build_corpus(spec: SpecBlueprint, workdir: Path, library_root: str | Path | None = None,
                 docs_dir: Path = DOCS_DIR) -> list[Chunk]:
    """The whole corpus, ordered contract -> library -> docs, each source in path order."""
    try:
        return contract_chunks(spec, workdir) + library_chunks(library_root) + docs_chunks(docs_dir)
    except LibraryError as exc:
        raise RagError(f"cannot read the spec library: {exc}") from exc


# ---------------------------------------------------------------- BM25

def query_text(spec: SpecBlueprint) -> str:
    """The query is the spec's interface plus its constraints, nothing else."""
    return " ".join([spec.backend_contract.interface, *spec.constraints])


@dataclass(frozen=True)
class Index:
    chunks: tuple[Chunk, ...]
    tf: tuple[Counter[str], ...]
    df: Counter[str]
    avg_len: float

    def to_dict(self) -> dict[str, Any]:
        return {"chunks": len(self.chunks), "avg_len": round(self.avg_len, 3)}


def build_index(chunks: list[Chunk]) -> Index:
    tfs = tuple(Counter(tokenize(c.text)) for c in chunks)
    df: Counter[str] = Counter()
    for tf in tfs:
        df.update(tf.keys())
    lengths = [sum(tf.values()) for tf in tfs]
    avg = (sum(lengths) / len(lengths)) if lengths else 0.0
    return Index(chunks=tuple(chunks), tf=tfs, df=df, avg_len=max(avg, AVG_LEN_FLOOR))


def bm25_score(query_terms: list[str], position: int, index: Index) -> float:
    """Okapi BM25 of one chunk against the query; 0.0 when no term matches."""
    tf = index.tf[position]
    length = sum(tf.values())
    n = len(index.chunks)
    score = 0.0
    for term in query_terms:
        if term not in tf:
            continue
        idf = math.log(1.0 + (n - index.df[term] + 0.5) / (index.df[term] + 0.5))
        saturation = tf[term] * (K1 + 1.0) / (tf[term] + K1 * (1.0 - B + B * length / index.avg_len))
        score += idf * saturation
    return score


def search(index: Index, query: str, top_k: int = 5) -> list[Hit]:
    """Top-k chunks by BM25; ties broken by chunk id. Chunks with score 0 are never returned."""
    terms = tokenize(query)
    if not terms or not index.chunks:
        return []
    scored = [(bm25_score(terms, i, index), i) for i in range(len(index.chunks))]
    scored = [row for row in scored if row[0] > 0.0]
    scored.sort(key=lambda row: (-row[0], index.chunks[row[1]].id))
    return [Hit(chunk=index.chunks[i], score=score, rank=rank + 1) for rank, (score, i) in enumerate(scored[:top_k])]


def retrieve(spec: SpecBlueprint, workdir: Path, top_k: int = 5, library_root: str | Path | None = None,
             docs_dir: Path = DOCS_DIR) -> list[Hit]:
    """Build the corpus and rank it in one call. Convenience wrapper for the composer."""
    return search(build_index(build_corpus(spec, workdir, library_root, docs_dir)), query_text(spec), top_k)


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lib_rag", description="Local BM25 retrieval over spec, library and docs chunks.")
    parser.add_argument("command", choices=["search"])
    parser.add_argument("--spec", required=True)
    parser.add_argument("--workdir", default=".")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--library-dir", default=None)
    parser.add_argument("--docs-dir", default=None, help="docs directory to index (default <repo>/docs)")
    args = parser.parse_args(argv)
    try:
        spec = load_spec(args.spec)
        workdir = Path(args.workdir).resolve()
        docs_dir = Path(args.docs_dir).resolve() if args.docs_dir else DOCS_DIR
        index = build_index(build_corpus(spec, workdir, args.library_dir, docs_dir))
        hits = search(index, query_text(spec), args.top)
    except (SpecError, RagError, LibraryError, OSError) as exc:
        print(json.dumps({"event": "rag_error", "error_type": type(exc).__name__, "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps({"event": "rag_search", "query": query_text(spec), "index": index.to_dict(),
                      "hits": [h.to_dict() for h in hits]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
