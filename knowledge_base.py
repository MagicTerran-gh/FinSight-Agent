"""Page-aware document retrieval. Only read files placed in knowledge/."""

import hashlib
import json
import math
import os
import uuid
from collections import Counter
from functools import lru_cache
from pathlib import Path

import httpx
import portalocker
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi

from retrieval import terms

splitter = RecursiveCharacterTextSplitter(
    chunk_size=480, chunk_overlap=80, separators=["。", "；", " ", ""]
)

NOTES = [
    "营收同比按本财年营收除以上财年营收再减一计算。缺少基期时不计算增速。",
    "毛利率为毛利润除以营业收入。部分公司未单列毛利润，可用营收减去营业成本计算。",
    "净利率为净利润除以营业收入。净利润是金额，净利率是百分比。",
    "研发费用率为研发费用占营业收入的比例，用于比较研发投入强度。",
    "营业收入和净利润等金额统一换算为亿美元。各公司财年截止日可能不同，同行比较需留意时间范围。",
]


def chunks(folder):
    for i, note in enumerate(NOTES):
        yield dict(source="FinSight 指标说明", page=i + 1, text=note)
    if folder is None:
        return
    for path in sorted(folder.glob("*")):
        if (
            path.is_symlink()
            or not path.is_file()
            or path.suffix.lower() not in {".pdf", ".md", ".txt"}
        ):
            continue
        if path.stat().st_size > 15_000_000:
            raise ValueError(f"{path.name} 超过 15 MB")
        if path.suffix.lower() == ".pdf":
            pages = (p.extract_text() or "" for p in PdfReader(path).pages)
        else:
            pages = [path.read_text(encoding="utf-8-sig")]
        for page, text in enumerate(pages, 1):
            text = " ".join(text.split())
            for part in splitter.split_text(text):
                yield dict(source=path.name, page=page, text=part)


def embedded(model, texts):
    vectors = []
    for i in range(0, len(texts), 16):
        response = httpx.post(
            "http://127.0.0.1:11434/api/embed",
            json={"model": model, "input": texts[i : i + 16]},
            timeout=45,
            trust_env=False,
        )
        response.raise_for_status()
        vectors.extend(response.json()["embeddings"])
    if len(vectors) != len(texts):
        raise ValueError("Embedding 数目不匹配")
    return vectors


CACHE = Path(__file__).parent / ".cache" / "documents"


def digest(folder, model):
    h = hashlib.sha256(json.dumps([NOTES, model, "split-v2"]).encode())
    if folder is not None:
        h.update(b"private")
        for p in sorted(folder.glob("*")):
            if (
                p.is_symlink()
                or not p.is_file()
                or p.suffix.lower() not in {".pdf", ".txt", ".md"}
            ):
                continue
            if p.stat().st_size > 15_000_000:
                raise ValueError(f"{p.name} 超过 15 MB")
            h.update(p.name.encode())
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


@lru_cache(maxsize=4)
def lexical(path):
    docs = json.loads(path.read_text(encoding="utf8"))
    tokens = [terms(d["text"]) for d in docs]
    bm = BM25Okapi([list(t.elements()) for t in tokens])
    df = Counter(t for bag in tokens for t in bag)
    weights = {
        t: 1 + math.log((1 + len(tokens)) / (1 + n)) for t, n in df.most_common(2048)
    }
    return docs, tokens, bm, weights


class Library:
    def __init__(self, folder=Path(__file__).parent / "knowledge"):
        self.model = os.getenv("FINSIGHT_EMBED_MODEL")
        self.root = CACHE / digest(folder, self.model)
        self.root.mkdir(parents=True, exist_ok=True)
        manifest = self.root / "docs.json"
        with self.lock():
            if not manifest.exists():
                docs = []
                for doc in chunks(folder):
                    if len(docs) >= 1500:
                        raise ValueError("文档超过 1500 段，请精简 knowledge 目录")
                    docs.append(doc)
                tmp = self.root / (uuid.uuid4().hex + ".tmp")
                tmp.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf8")
                tmp.replace(manifest)
            self.docs, tokens, self.bm, self.weights = lexical(manifest)
            with self.open_db() as client:
                exists = client.collection_exists("docs")
                if exists and client.count("docs").count == len(self.docs):
                    return
                vectors = (
                    embedded(self.model, [d["text"] for d in self.docs])
                    if self.model
                    else [self.vector(t) for t in tokens]
                )
                if exists:
                    client.delete_collection("docs")
                client.create_collection(
                    "docs",
                    vectors_config=models.VectorParams(
                        size=len(vectors[0]), distance=models.Distance.COSINE
                    ),
                )
                client.upsert(
                    "docs",
                    points=[
                        models.PointStruct(id=i, vector=v)
                        for i, v in enumerate(vectors)
                    ],
                )

    def lock(self):
        return portalocker.Lock(str(self.root / "access.lock"), timeout=90)

    def open_db(self):
        from contextlib import closing

        return closing(
            QdrantClient(
                path=str(self.root / "qdrant"), force_disable_check_same_thread=True
            )
        )

    def vector(self, bag):
        return [bag[t] * w for t, w in self.weights.items()]

    def search(self, q, k=3):
        bag = terms(q)
        if not bag:
            return []
        vec = embedded(self.model, [q])[0] if self.model else self.vector(bag)
        with self.lock(), self.open_db() as client:
            dense = client.query_points("docs", query=vec, limit=16).points
        scores = self.bm.get_scores(list(bag))
        fused = Counter()
        for ranking in (
            [p.id for p in dense if p.score > 0.12],
            [int(i) for i in scores.argsort()[::-1][:16] if scores[i] > 0],
        ):
            for rank, i in enumerate(ranking):
                fused[i] += 1 / (60 + rank)
        # RRF, then boost exact phrases and two-character coverage.
        pairs = {t for t in bag if len(t) == 2}
        for i in fused:
            s = self.docs[i]["text"]
            coverage = sum(t in s for t in pairs) / max(1, len(pairs))
            fused[i] += 0.04 * coverage + 0.05 * (q in s)
        return [
            self.docs[i]
            for i, score in fused.most_common(k)
            if self.model or not pairs or any(t in self.docs[i]["text"] for t in pairs)
        ]


if __name__ == "__main__":
    for lib in (Library(None), Library()):
        print("Indexed", len(lib.docs), "chunks", lib.root.name[:12])
