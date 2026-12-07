"""Knowledge base for "Ask AP Air" (docs/assistant.md): our FAQ draft, short sourced notes on
air pollution, health and policy (docs/kb/*.md, since 27 Oct 2026), chosen project docs
(methods, sources, limits) and the CPCB AQI categories with their health texts.

Every chunk has a `source`, the line shown under an answer that used it: the section's own
"Source: ..." line in the docs/kb notes, else the project document it comes from.

The documents are cut into sections at their "##"/"###" headings (long sections into
~1,200-character pieces). Search: multilingual embeddings (bge-m3 on our Ollama, so a Telugu
question finds English text), cached in data/processed/assistant/; when the embedding model
is not available (GPU busy, server down), a keyword search (BM25) answers instead.
"""

import hashlib
import json
import math
import re
from pathlib import Path

import httpx
import numpy as np

from backend.services.assistant import texts

ROOT = texts.ROOT
DOCS = [
    "docs/kb/faq.md", "docs/kb/pollution_basics.md", "docs/kb/health_protection.md",
    "docs/kb/standards_policy.md", "docs/aqi_method.md", "docs/map_method.md", "docs/forecast.md",
    "docs/routing_v2.md", "docs/routing_city.md",
    "docs/industries.md", "docs/news.md", "docs/firms.md", "docs/gee.md", "docs/i18n.md",
]  # fmt: skip
EMBED_MODEL = "bge-m3"
MAX_CHARS = 1200
WORD = re.compile(r"[\wఀ-౿]+", re.UNICODE)


def sections(name: str, md: str) -> list[dict]:
    """A document's sections: {doc, title, text}, long ones split at paragraphs."""
    out, title, buf = [], name, []

    def flush():
        body = "\n".join(buf).strip()
        if not body:
            return
        piece = ""
        for para in re.split(r"\n\s*\n", body):
            if piece and len(piece) + len(para) > MAX_CHARS:
                out.append({"doc": name, "title": title, "text": piece.strip()})
                piece = ""
            piece += para + "\n\n"
        if piece.strip():
            out.append({"doc": name, "title": title, "text": piece.strip()})

    for line in md.splitlines():
        if re.match(r"^#{1,3} ", line):
            flush()
            title, buf = line.lstrip("#").strip(), []
        else:
            buf.append(line)
    flush()
    return out


SOURCE_LINE = re.compile(r"\n?Source:\s*(.+)$", re.DOTALL)
DOC_SOURCES = {"faq.md": "AP Air Quality FAQ (faq.md)", "CPCB AQI categories": "CPCB, National Air Quality Index (2014)"}


def with_sources(chunks: list[dict]) -> list[dict]:
    """Move a section's "Source: ..." line into chunk["source"] (else name the document)."""
    for c in chunks:
        m = SOURCE_LINE.search(c["text"])
        if m:
            c["source"] = " ".join(m.group(1).split())
            c["text"] = c["text"][: m.start()].strip() + f" (Source: {c['source']})"
        else:
            c["source"] = DOC_SOURCES.get(c["doc"], f"AP Air Quality project notes ({c['doc']})")
    return chunks


def category_sections() -> list[dict]:
    """CPCB categories with the health texts the website shows (English; Telugu in the tool)."""
    rows = []
    for name, aqi_top, pm_top in texts.CATEGORIES:
        h = texts.health(name, "en")
        rng = (
            f"AQI up to {aqi_top:g}, PM2.5 (24-h) up to {pm_top:g} µg/m³"
            if aqi_top != float("inf")
            else "AQI above 400, PM2.5 above 250 µg/m³"
        )
        rows.append({"doc": "CPCB AQI categories", "title": f"{name} ({rng})",
                     "text": f"{name}: {rng}. CPCB possible health impact: {h['cpcb_health_impact']}. "
                             f"Advice for sensitive groups: {h['advice_sensitive_groups']} "
                             f"Advice for everyone: {h['advice_everyone']} {h['disclaimer']}"})  # fmt: skip
    return rows


def load_chunks() -> list[dict]:
    chunks = category_sections()
    for rel in DOCS:
        p = ROOT / rel
        if p.exists():
            chunks += sections(Path(rel).name, p.read_text(encoding="utf-8"))
    return with_sources(chunks)


def tokens(s: str) -> list[str]:
    return [w.casefold() for w in WORD.findall(s)]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.4, b: float = 0.75):
        self.docs = [tokens(d) for d in docs]
        self.k1, self.b = k1, b
        self.avg = sum(map(len, self.docs)) / max(1, len(self.docs))
        df: dict[str, int] = {}
        for d in self.docs:
            for w in set(d):
                df[w] = df.get(w, 0) + 1
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def scores(self, query: str) -> np.ndarray:
        q = tokens(query)
        out = np.zeros(len(self.docs))
        for i, d in enumerate(self.docs):
            tf: dict[str, int] = {}
            for w in d:
                tf[w] = tf.get(w, 0) + 1
            s = 0.0
            for w in q:
                if w in tf:
                    f = tf[w]
                    s += (
                        self.idf.get(w, 0)
                        * f
                        * (self.k1 + 1)
                        / (f + self.k1 * (1 - self.b + self.b * len(d) / self.avg))
                    )
            out[i] = s
        return out


class KnowledgeBase:
    def __init__(self, ollama_url: str | None, cache_dir: Path, timeout: float = 60):
        self.url, self.cache_dir, self.timeout = ollama_url, Path(cache_dir), timeout
        self.chunks = load_chunks()
        self.bm25 = BM25([f"{c['title']} {c['text']}" for c in self.chunks])
        self._vectors: np.ndarray | None = None
        self.mode = "bm25"

    def _embed(self, inputs: list[str]) -> np.ndarray:
        r = httpx.post(f"{self.url}/api/embed", json={"model": EMBED_MODEL, "input": inputs, "keep_alive": "10m"},
                       timeout=self.timeout)  # fmt: skip
        r.raise_for_status()
        v = np.asarray(r.json()["embeddings"], dtype=np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)

    def vectors(self) -> np.ndarray | None:
        """Chunk embeddings, from the cache when the texts are unchanged."""
        if self._vectors is not None or not self.url:
            return self._vectors
        key = hashlib.sha1(
            json.dumps(self.chunks, ensure_ascii=False).encode()
        ).hexdigest()[:16]
        path = self.cache_dir / f"kb_{EMBED_MODEL}_{key}.npy"
        if path.exists():
            self._vectors = np.load(path)
            return self._vectors
        try:
            vecs = np.concatenate([self._embed([f"{c['title']}\n{c['text']}" for c in self.chunks[i : i + 32]])
                                   for i in range(0, len(self.chunks), 32)])  # fmt: skip
        except (httpx.HTTPError, KeyError, ValueError):
            return None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        np.save(path, vecs)
        self._vectors = vecs
        return vecs

    def search(self, query: str, k: int = 4) -> list[dict]:
        vecs = self.vectors()
        scores = None
        if vecs is not None:
            try:
                q = self._embed([query])[0]
                dense = vecs @ q
                kw = self.bm25.scores(query)
                kw = kw / kw.max() if kw.max() > 0 else kw
                scores = dense + 0.3 * kw  # mostly meaning, a little exact wording
                self.mode = "embeddings"
            except (httpx.HTTPError, KeyError, ValueError):
                scores = None
        if scores is None:
            scores = self.bm25.scores(query)
            self.mode = "bm25"
        best = np.argsort(-scores)[:k]
        return [self.chunks[i] for i in best if scores[i] > 0]
