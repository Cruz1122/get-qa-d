"""Lightweight traceable knowledge chunker and BM25 retriever (stdlib only)."""
from __future__ import annotations
from collections import Counter
import math
import re
import unicodedata


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize('NFKD', text)
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r'[a-z0-9_]+', _fold(text)) if len(t) > 1]


def _slug(text: str) -> str:
    slug = re.sub(r'[^a-z0-9]+', '-', _fold(text)).strip('-')
    return (slug[:48].rstrip('-')) or 'section'


def chunk_document(source: str, text: str, *, max_chars: int = 900) -> list[dict]:
    """Split a UTF-8 document into traceable chunks with stable IDs."""
    source = source.strip()
    if not source:
        raise ValueError('source name required')
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f'{source} must be nonempty text')

    sections: list[tuple[str, list[str]]] = []
    heading = 'intro'
    buf: list[str] = []

    for line in text.splitlines():
        m = re.match(r'^\s{0,3}#{1,6}\s+(.+?)\s*#*$', line)
        if m:
            if any(x.strip() for x in buf):
                sections.append((heading, buf))
            heading = m.group(1).strip()
            buf = [line]
        else:
            buf.append(line)
    if any(x.strip() for x in buf):
        sections.append((heading, buf))

    chunks: list[dict] = []
    counts: dict[str, int] = {}

    for title, lines in sections:
        body = '\n'.join(lines).strip()
        if not body:
            continue
        parts = _split_body(body, max_chars)
        slug = _slug(title)
        for part in parts:
            counts[slug] = counts.get(slug, 0) + 1
            cid = f'{source}:{slug}#{counts[slug]}'
            chunks.append({
                'id': cid,
                'source': source,
                'heading': title,
                'text': part,
                'tokens': tokenize(title + ' ' + part),
            })
    return chunks


def _split_body(body: str, max_chars: int) -> list[str]:
    if len(body) <= max_chars:
        return [body]
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', body) if p.strip()]
    parts: list[str] = []
    current = ''
    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                parts.append(current)
                current = ''
            for i in range(0, len(para), max_chars):
                parts.append(para[i:i + max_chars].strip())
        elif not current:
            current = para
        elif len(current) + 2 + len(para) <= max_chars:
            current = current + '\n\n' + para
        else:
            parts.append(current)
            current = para
    if current:
        parts.append(current)
    return parts


class KnowledgeIndex:
    """In-memory BM25 index over traceable document chunks."""

    def __init__(self, chunks: list[dict] | None = None):
        self.chunks: list[dict] = []
        self._by_id: dict[str, dict] = {}
        self._df: Counter[str] = Counter()
        self._avgdl: float = 0.0
        if chunks:
            for c in chunks:
                self._add_chunk(c)
            self._rebuild_stats()

    def _add_chunk(self, chunk: dict) -> None:
        cid = chunk['id']
        if cid in self._by_id:
            return
        entry = {
            'id': cid,
            'source': chunk['source'],
            'heading': chunk['heading'],
            'text': chunk['text'],
            'tokens': list(chunk.get('tokens') or tokenize(chunk['heading'] + ' ' + chunk['text'])),
        }
        self.chunks.append(entry)
        self._by_id[cid] = entry

    def _rebuild_stats(self) -> None:
        self._df = Counter()
        total = 0
        for c in self.chunks:
            toks = c['tokens']
            total += len(toks)
            for term in set(toks):
                self._df[term] += 1
        self._avgdl = (total / len(self.chunks)) if self.chunks else 0.0

    @classmethod
    def from_context(cls, context: dict[str, str], *, max_chars: int = 900) -> KnowledgeIndex:
        chunks: list[dict] = []
        for source, text in context.items():
            if isinstance(text, str) and text.strip():
                chunks.extend(chunk_document(source, text, max_chars=max_chars))
        return cls(chunks)

    def ids(self) -> set[str]:
        return set(self._by_id)

    def get(self, chunk_id: str) -> dict | None:
        c = self._by_id.get(chunk_id)
        if not c:
            return None
        return {'id': c['id'], 'source': c['source'], 'heading': c['heading'], 'text': c['text']}

    def search(self, query: str, *, top_k: int = 6, sources: set[str] | None = None) -> list[dict]:
        if top_k < 1:
            raise ValueError('top_k must be >= 1')
        if not self.chunks:
            return []
        q_terms = tokenize(query)
        candidates = [c for c in self.chunks if not sources or c['source'] in sources]
        if not candidates:
            return []
        if not q_terms:
            return [
                {'id': c['id'], 'source': c['source'], 'heading': c['heading'], 'text': c['text'], 'score': 0.0}
                for c in candidates[:top_k]
            ]

        n_docs = len(self.chunks)
        avgdl = self._avgdl or 1.0
        k1 = 1.5
        b = 0.75
        scored: list[tuple[float, int, dict]] = []
        for idx, c in enumerate(candidates):
            toks = c['tokens']
            dl = len(toks)
            tf = Counter(toks)
            score = 0.0
            for term in q_terms:
                freq = tf.get(term, 0)
                if not freq:
                    continue
                df = self._df.get(term, 0)
                idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                denom = freq + k1 * (1.0 - b + b * dl / avgdl)
                score += idf * (freq * (k1 + 1.0) / denom)
            if score > 0.0:
                scored.append((score, -idx, c))

        scored.sort(key=lambda item: (-item[0], -item[1]))
        return [
            {
                'id': c['id'],
                'source': c['source'],
                'heading': c['heading'],
                'text': c['text'],
                'score': round(score, 4),
            }
            for score, _, c in scored[:top_k]
        ]

    def to_dict(self) -> dict:
        return {
            'version': 1,
            'chunks': [
                {'id': c['id'], 'source': c['source'], 'heading': c['heading'], 'text': c['text']}
                for c in self.chunks
            ],
        }

    @classmethod
    def from_dict(cls, data: dict) -> KnowledgeIndex:
        if not isinstance(data, dict) or not isinstance(data.get('chunks'), list):
            raise ValueError('invalid knowledge index')
        return cls(data['chunks'])
