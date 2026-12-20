"""RAG 知识库（L3 语义记忆）。

文档 → 切分 → 向量化 → 存 SQLite → 余弦 Top-K。

向量化双通道：
- ``api``：OpenAI 兼容 embedding 端点（默认智谱 embedding-3，需账号含该权益）；
- ``local``：字符 n-gram 哈希向量（纯 numpy，离线零成本）——API 不可用/429/无 key
  时自动兜底，保证演示链路不依赖任何密钥。

每个分块记录向量化来源（provider），检索时全库词法匹配，按来源叠加向量分数，
两种向量空间不混算。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import Counter
from pathlib import Path

import httpx
import numpy as np

from .. import config, db

log = logging.getLogger("rag")

# 切分参数：中文按句聚合到 ~500 字，重叠 ~80 字
CHUNK_SIZE = 500
CHUNK_OVERLAP = 80

LOCAL_DIM = 512


# ---------- 向量化 ----------

async def embed_texts_api(texts: list[str]) -> list[list[float]]:
    cfg = config.effective_embedding()
    if not cfg.get("api_key"):
        raise RuntimeError("未配置 embedding API key")
    async with httpx.AsyncClient(timeout=60) as cli:
        r = await cli.post(
            cfg["base_url"].rstrip("/") + "/embeddings",
            json={"model": cfg["model"], "input": texts},
            headers={"Authorization": f"Bearer {cfg['api_key']}"},
        )
    r.raise_for_status()
    data = r.json()
    return [item["embedding"] for item in data["data"]]


def _hash_feature(token: str, dim: int = LOCAL_DIM) -> int:
    return int.from_bytes(hashlib.md5(token.encode("utf-8")).digest()[:4], "little") % dim


def local_embed(texts: list[str]) -> list[list[float]]:
    """字符 2/3-gram 哈希 TF 向量，L2 归一化。确定性、离线、语义弱但关键词命中稳。"""
    out = []
    for text in texts:
        text = re.sub(r"\s+", "", text)
        vec = np.zeros(LOCAL_DIM, dtype=np.float32)
        grams = [text[i:i + n] for n in (2, 3) for i in range(len(text) - n + 1)]
        if not grams:
            out.append([0.0] * LOCAL_DIM)
            continue
        counts = Counter(grams)
        for g, c in counts.items():
            vec[_hash_feature(g)] += 1.0 + math.log(c)
        n = float(np.linalg.norm(vec)) or 1.0
        out.append((vec / n).tolist())
    return out


async def embed_texts(texts: list[str]) -> tuple[list[list[float]], str]:
    """返回 (向量列表, provider)。API 失败自动降级 local。"""
    try:
        vectors = await embed_texts_api(texts)
        if len(vectors) != len(texts):
            raise ValueError("向量服务返回的分块数量不完整")
        return vectors, "api"
    except Exception:
        return local_embed(texts), "local"


# ---------- 词法检索（BM25） ----------

_NON_WORD = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")
_WORD = re.compile(r"[A-Za-z0-9]+")
_HAN = re.compile(r"[\u4e00-\u9fff]+")


def lexical_tokens(text: str) -> list[str]:
    """字符二元组 + 英文/数字词。中文没有空格分词，二元组是稳妥的词法单元。"""
    clean = _NON_WORD.sub(" ", text)
    words = [w.lower() for w in _WORD.findall(clean)]
    han = "".join(_HAN.findall(clean))
    return [han[i:i + 2] for i in range(len(han) - 1)] + words


def bm25_scores(query: str, docs: list[str], k1: float = 1.2, b: float = 0.6) -> np.ndarray:
    """各文档对查询的 BM25 得分（词法单元在查询里出现几次就计几次权重）。"""
    q_tokens = lexical_tokens(query)
    d_tokens = [lexical_tokens(d) for d in docs]
    n = len(d_tokens)
    df: Counter = Counter()
    for toks in d_tokens:
        df.update(set(toks))
    avgdl = (sum(len(t) for t in d_tokens) / n) or 1.0
    out = np.zeros(n)
    for i, toks in enumerate(d_tokens):
        tf = Counter(toks)
        for t, qf in Counter(q_tokens).items():
            f = tf.get(t, 0)
            if not f:
                continue
            idf = math.log(1.0 + (n - df[t] + 0.5) / (df[t] + 0.5))
            out[i] += qf * idf * f * (k1 + 1.0) / (f + k1 * (1.0 - b + b * len(toks) / avgdl))
    return out


# ---------- 切分 ----------

def split_text(text: str) -> list[str]:
    """按句边界聚合切分，带重叠窗口。"""
    text = re.sub(r"\s+", " ", text).strip()
    sentences = re.split(r"(?<=[。！？；\n])", text)
    chunks: list[str] = []
    buf = ""
    for s in sentences:
        if not s:
            continue
        if len(buf) + len(s) <= CHUNK_SIZE:
            buf += s
        else:
            if buf:
                chunks.append(buf)
            # 重叠：带上前一块尾部
            buf = (buf[-CHUNK_OVERLAP:] if len(buf) > CHUNK_OVERLAP else buf) + s
            while len(buf) > CHUNK_SIZE:  # 单句超长的极端情况硬切
                chunks.append(buf[:CHUNK_SIZE])
                buf = buf[CHUNK_SIZE - CHUNK_OVERLAP:]
    if buf.strip():
        chunks.append(buf)
    return [c.strip() for c in chunks if c.strip()]


# ---------- 文档入库 ----------

async def add_document(title: str, text: str, source_path: str | None = None, *, offline: bool = False) -> dict:
    chunks = split_text(text)
    if not chunks:
        return {"ok": False, "error": "文档内容为空"}

    vectors, provider = (local_embed(chunks), "local") if offline else await embed_texts(chunks)
    with db.db() as conn:
        _ensure_provider_column(conn)
        cur = conn.execute(
            "INSERT INTO kb_documents (title, source_path, n_chunks, content_hash) VALUES (?,?,?,?)",
            (title, source_path, len(chunks), _content_hash(text)),
        )
        doc_id = cur.lastrowid
        for i, (chunk, vec) in enumerate(zip(chunks, vectors)):
            conn.execute(
                "INSERT INTO kb_chunks (doc_id, idx, content, embedding, provider) VALUES (?,?,?,?,?)",
                (doc_id, i, chunk, json.dumps(vec), provider),
            )
    return {"ok": True, "doc_id": doc_id, "title": title,
            "分块数": len(chunks), "向量化": provider}


def _ensure_provider_column(conn) -> None:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(kb_chunks)").fetchall()]
    if "provider" not in cols:
        conn.execute("ALTER TABLE kb_chunks ADD COLUMN provider TEXT DEFAULT 'api'")


def delete_document(doc_id: int) -> None:
    with db.db() as conn:
        conn.execute("DELETE FROM kb_chunks WHERE doc_id=?", (doc_id,))
        conn.execute("DELETE FROM kb_documents WHERE id=?", (doc_id,))


def list_documents() -> list[dict]:
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, title, source_path, n_chunks, created_at FROM kb_documents ORDER BY id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- 检索 ----------

async def search(args: dict) -> dict:
    """全库词法打分。在线查询失败或维度改变时保留词法结果。"""
    query = str(args["query"]).strip()
    k = min(50, max(1, int(args.get("top_k", 5))))
    with db.db() as conn:
        _ensure_provider_column(conn)
        rows = conn.execute(
            "SELECT c.doc_id,c.idx,c.content,c.embedding,c.provider,d.title "
            "FROM kb_chunks c JOIN kb_documents d ON c.doc_id=d.id ORDER BY c.id"
        ).fetchall()
    providers = {r["provider"] or "api" for r in rows}
    vectors = {}
    if "local" in providers:
        vectors["local"] = local_embed([query])[0]
    if "api" in providers and query:
        try:
            vectors["api"] = (await embed_texts_api([query]))[0]
        except Exception:
            log.warning("在线向量不可用，使用全库 BM25 检索")
    scores = bm25_scores(query, [r["content"] for r in rows]) if rows else []
    peak = max(scores, default=0) or 1
    hits = []
    for row, lexical in zip(rows, scores):
        provider = row["provider"] or "api"
        cosine = 0.
        if provider in vectors:
            try:
                q = np.asarray(vectors[provider], dtype=float)
                v = np.asarray(json.loads(row["embedding"]), dtype=float)
                if q.ndim == 1 and q.shape == v.shape and np.isfinite(v).all():
                    cosine = float(q @ v) / (float(np.linalg.norm(q)*np.linalg.norm(v)) or 1.)
            except (ValueError, TypeError):
                pass
        # 哈希碰撞不构成相关证据。语义向量允许同义词命中。
        if lexical <= 0 and not (provider == "api" and cosine >= .55):
            continue
        score = .65 * lexical / peak + .35 * max(0., cosine)
        hits.append({"score": round(float(score), 4), **{key: row[key] for key in
                     ("doc_id", "idx", "title", "content")}})
    hits.sort(key=lambda r: -r["score"])
    hits = hits[:k]
    return {"query": query, "向量化": "+".join(sorted(vectors)) or "BM25",
            "命中数": len(hits), "片段": hits}


def _content_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


async def seed_knowledge() -> int:
    """把 knowledge_seed/ 下的 md 文档灌入知识库；预置文档内容有更新则重建其索引。返回新建/重建的文档数。"""
    seed_dir = config.PROJECT_ROOT / "knowledge_seed"
    if not seed_dir.exists():
        return 0
    n = 0
    for path in sorted(seed_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        digest = _content_hash(text)
        # 按标题识别预置文档：项目挪了位置（路径变了）也不会重复灌入
        with db.db() as conn:
            row = conn.execute(
                "SELECT id, content_hash FROM kb_documents WHERE title=? AND source_path LIKE '%knowledge_seed%'",
                (path.stem,),
            ).fetchone()
        if row and row["content_hash"] == digest:
            continue
        try:
            if row:
                delete_document(row["id"])
            await add_document(path.stem, text, str(path), offline=True)
            n += 1
        except Exception as exc:
            log.warning("预置知识 %s 灌库失败: %s", path.name, exc)
    return n


def register_all() -> None:
    from .registry import register

    register("search_knowledge", {
        "name": "search_knowledge",
        "description": "检索本地垂域知识库：拥堵治理措施、案例、政策文件、用户上传资料",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索问题，如 潮汐车道 适用条件"},
            "top_k": {"type": "integer", "description": "返回片段数，默认5"},
        }, "required": ["query"]},
    }, search)
