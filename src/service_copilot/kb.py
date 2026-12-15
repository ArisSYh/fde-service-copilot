from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_ALNUM_RE = re.compile(r"[a-z0-9]+")
_SENTENCE_SPLIT_RE = re.compile(r"[^。！？\n]+[。！？]?")

# Bigram stop words keep the refusal gate focused on content words.
STOPWORDS: Set[str] = {
    "怎么", "如何", "什么", "哪些", "可以", "是否", "需要", "一下", "这个", "那个",
    "我们", "你们", "请问", "告诉", "帮我", "一个", "还是", "已经", "如果", "因为",
    "所以", "那么", "然后", "今天", "明天", "现在", "具体", "应该", "有没有", "多少",
    "为什么", "介绍", "怎么样", "多久", "立即", "马上", "立刻", "尽快", "我写", "写一",
    "一首", "首诗", "天气", "么样", "要求", "有什", "么时", "哪个", "时候", "计算",
}


def tokenize(text: str) -> List[str]:
    text = (text or "").lower()
    tokens: List[str] = []
    for match in _ALNUM_RE.finditer(text):
        tokens.append(match.group(0))
    for match in _CJK_RE.finditer(text):
        run = match.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return [t for t in tokens if t not in STOPWORDS]


@dataclass
class Chunk:
    id: str
    source: str
    doc_title: str
    heading: str
    text: str
    tokens: List[str] = field(default_factory=list)


@dataclass
class SearchHit:
    chunk: Chunk
    score: float


def _parse_document(path: Path) -> List[Chunk]:
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    doc_title = path.stem
    for line in lines:
        if line.startswith("# "):
            doc_title = line[2:].strip()
            break

    start = None
    for index, line in enumerate(lines):
        if line.startswith("## "):
            start = index
            break

    sections: List[Tuple[str, str]] = []
    if start is None:
        body = "\n".join(lines).strip()
        if body:
            sections.append(("全文", body))
    else:
        heading = ""
        body_lines: List[str] = []
        for line in lines[start:]:
            if line.startswith("## "):
                if heading and any(part.strip() for part in body_lines):
                    sections.append((heading, "\n".join(body_lines).strip()))
                heading = line[3:].strip()
                body_lines = []
            else:
                body_lines.append(line)
        if heading and any(part.strip() for part in body_lines):
            sections.append((heading, "\n".join(body_lines).strip()))

    chunks: List[Chunk] = []
    for index, (heading, text) in enumerate(sections, start=1):
        clean_text = "\n".join(line for line in text.splitlines() if line.strip() and line.strip() != ">")
        chunks.append(
            Chunk(
                id=f"{path.stem}#{index}",
                source=path.name,
                doc_title=doc_title,
                heading=heading,
                text=clean_text,
                tokens=tokenize(clean_text) + tokenize(heading) * 3 + tokenize(doc_title),
            )
        )
    return chunks


class KnowledgeBase:
    """A small, dependency-free BM25 index with an explicit evidence gate."""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.chunks: List[Chunk] = list(chunks)
        self._lengths = [max(1, len(chunk.tokens)) for chunk in self.chunks]
        self._avgdl = sum(self._lengths) / len(self._lengths) if self._lengths else 0.0
        df: Counter = Counter()
        for chunk in self.chunks:
            for token in set(chunk.tokens):
                df[token] += 1
        count = max(1, len(self.chunks))
        self._idf: Dict[str, float] = {
            token: math.log((count - freq + 0.5) / (freq + 0.5) + 1.0)
            for token, freq in df.items()
        }
        self.vocab: Set[str] = set(df)

    @classmethod
    def from_dir(cls, directory: Path) -> "KnowledgeBase":
        chunks: List[Chunk] = []
        for path in sorted(Path(directory).glob("*.md")):
            chunks.extend(_parse_document(path))
        return cls(chunks)

    def by_id(self, chunk_id: str) -> Optional[Chunk]:
        for chunk in self.chunks:
            if chunk.id == chunk_id:
                return chunk
        return None

    def search(self, query: str, k: int = 3) -> List[SearchHit]:
        query_tokens = Counter(tokenize(query))
        k1, b = 1.5, 0.75
        scored: List[SearchHit] = []
        for chunk, length in zip(self.chunks, self._lengths):
            counts = Counter(chunk.tokens)
            score = 0.0
            for token, query_tf in query_tokens.items():
                tf = counts.get(token, 0)
                if not tf:
                    continue
                idf = self._idf.get(token, 0.0)
                denom = tf + k1 * (1.0 - b + b * length / (self._avgdl or 1.0))
                score += query_tf * idf * (tf * (k1 + 1.0) / denom)
            scored.append(SearchHit(chunk=chunk, score=score))
        scored.sort(key=lambda hit: hit.score, reverse=True)
        return scored[:k]

    def gate(self, query: str, hits: Sequence[SearchHit]) -> Tuple[bool, List[str]]:
        if not hits:
            return False, []
        top = hits[0]
        terms = set(tokenize(query))
        matched = sorted(terms & set(top.chunk.tokens))
        return bool(matched) and top.score > 0.0, matched

    def compose_extractive(self, query: str, hits: Sequence[SearchHit]) -> Tuple[str, List[str]]:
        """Return a grounded, cited extract. Used when no model is configured.

        Policy documents in this demo put the operative rule in the first one or
        two sentences of a section, so the extract keeps those sentences and
        attaches the chunk id. LLM mode replaces this with a drafted answer and
        the same citation check.
        """
        if not hits:
            return "", []
        hit = hits[0]
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.findall(hit.chunk.text) if s.strip()]
        if not sentences:
            sentences = [hit.chunk.text.strip()]
        body = "".join(sentences[:2])
        answer = f"根据《{hit.chunk.doc_title}》〈{hit.chunk.heading}〉：{body}[来源: {hit.chunk.id}]"
        return answer, [hit.chunk.id]

    def retrieve_ids(self, hits: Sequence[SearchHit]) -> List[str]:
        return [hit.chunk.id for hit in hits]
