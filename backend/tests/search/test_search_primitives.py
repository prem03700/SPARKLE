import asyncio
import math
import random
import sqlite3
import subprocess
import sys

import pytest

from sparkle.search import (
    GatewayEmbedder,
    HashEmbedder,
    VectorError,
    VectorMatrix,
    build_match_query,
    cosine,
    decode_vector,
    encode_vector,
    light_stem,
    reciprocal_rank_fusion,
)
from sparkle.search.embedders import EmbeddingError
from sparkle.search.vectors import HAVE_NUMPY

HOSTILE = [
    'NEAR(a b, 2)',
    '"unterminated',
    "text:secret OR 1=1",
    "a AND NOT b",
    "foo*",
    "-minus +plus ^caret",
    "col1:x col2:y",
    "'; DROP TABLE t; --",
    "(((",
    "AND OR NOT NEAR",
]


def test_build_match_query_quotes_every_term_and_neutralises_operators():
    q = build_match_query("NEAR(a b, 2) AND secret*")
    assert q is not None
    assert all(part.startswith('"') and part.endswith('"') for part in q.split(" OR "))
    assert "*" not in q and "(" not in q


def test_build_match_query_empty_and_stopword_only():
    assert build_match_query("   ...  !!! ") is None
    assert build_match_query("the and of") is not None  # falls back to the raw tokens


def test_build_match_query_caps_terms_and_dedupes():
    q = build_match_query(" ".join(f"word{i}" for i in range(100)) + " word0 word0")
    assert q is not None
    parts = q.split(" OR ")
    assert len(parts) == 24 and len(set(parts)) == 24


@pytest.mark.parametrize("hostile", HOSTILE)
def test_hostile_queries_never_break_real_fts5(hostile):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE t USING fts5(body, tokenize='porter unicode61')")
    conn.execute("INSERT INTO t(body) VALUES ('secret plan near the minus caret')")
    query = build_match_query(hostile)
    if query is not None:
        conn.execute("SELECT rowid FROM t WHERE t MATCH ?", (query,)).fetchall()


def test_stemmer_examples():
    assert light_stem("running") == "run"
    assert light_stem("stopped") == "stop"
    assert light_stem("studies") == "study"
    assert light_stem("boxes") == "box"
    assert light_stem("cats") == "cat"
    assert light_stem("class") == "class"
    assert light_stem("is") == "is"


def test_vector_roundtrip_and_validation():
    blob = encode_vector([0.5, -1.25, 3.0])
    assert len(blob) == 12
    assert list(decode_vector(blob)) == [0.5, -1.25, 3.0]
    with pytest.raises(VectorError):
        encode_vector([1.0, math.nan])
    with pytest.raises(VectorError):
        encode_vector([math.inf])
    with pytest.raises(VectorError):
        decode_vector(b"\x00\x00\x00")
    with pytest.raises(VectorError):
        cosine([1.0], [1.0, 2.0])


def _random_matrix(n=200, dims=32, seed=7):
    rng = random.Random(seed)
    vectors = [[rng.gauss(0, 1) for _ in range(dims)] for _ in range(n)]
    return [f"k{i}" for i in range(n)], vectors


def test_top_k_matches_exact_cosine_and_filters_before_scoring():
    keys, vectors = _random_matrix()
    matrix = VectorMatrix(keys, [encode_vector(v) for v in vectors], 32, use_numpy=False)
    query = [random.Random(1).gauss(0, 1) for _ in range(32)]
    expected = sorted(((cosine(query, v), k) for k, v in zip(keys, vectors, strict=True)), reverse=True)
    got = matrix.top_k(query, 5)
    assert [k for k, _ in got] == [k for _, k in expected[:5]]
    assert got[0][1] == pytest.approx(expected[0][0], abs=1e-5)
    allowed = {"k3", "k4", "k5"}
    restricted = matrix.top_k(query, 10, allowed=allowed)
    assert {k for k, _ in restricted} <= allowed and len(restricted) == 3
    assert matrix.top_k(query, 10, allowed=set()) == []


@pytest.mark.skipif(not HAVE_NUMPY, reason="numpy not installed")
def test_numpy_and_pure_python_paths_agree():
    keys, vectors = _random_matrix(n=300, dims=48, seed=11)
    blobs = [encode_vector(v) for v in vectors]
    fast = VectorMatrix(keys, blobs, 48, use_numpy=True)
    slow = VectorMatrix(keys, blobs, 48, use_numpy=False)
    rng = random.Random(3)
    for _ in range(10):
        query = [rng.gauss(0, 1) for _ in range(48)]
        a, b = fast.top_k(query, 7), slow.top_k(query, 7)
        assert [k for k, _ in a] == [k for k, _ in b]
        assert [s for _, s in a] == pytest.approx([s for _, s in b], abs=1e-5)
        allowed = {f"k{i}" for i in range(0, 300, 3)}
        assert [k for k, _ in fast.top_k(query, 7, allowed=allowed)] == [
            k for k, _ in slow.top_k(query, 7, allowed=allowed)
        ]


def test_matrix_rejects_wrong_dimensions():
    with pytest.raises(VectorError):
        VectorMatrix(["a"], [encode_vector([1.0, 0.0])], 3)
    matrix = VectorMatrix(["a"], [encode_vector([1.0, 0.0])], 2)
    with pytest.raises(VectorError):
        matrix.top_k([1.0, 0.0, 0.0], 1)
    assert VectorMatrix([], [], 2).top_k([1.0, 0.0], 3) == []


def test_rrf_ranks_agreement_highest_and_is_deterministic():
    fused = reciprocal_rank_fusion({"bm25": ["a", "b", "c"], "vec": ["b", "a", "d"]})
    assert [h.key for h in fused][:2] == ["a", "b"]
    assert fused[0].ranks == {"bm25": 1, "vec": 2}
    assert [h.key for h in fused] == [h.key for h in reciprocal_rank_fusion({"bm25": ["a", "b", "c"], "vec": ["b", "a", "d"]})]
    weighted = reciprocal_rank_fusion({"bm25": ["a"], "vec": ["b"]}, weights={"vec": 3.0})
    assert weighted[0].key == "b"
    dup = reciprocal_rank_fusion({"x": ["a", "a", "a", "b"]})
    assert dup[0].ranks["x"] == 1 and dup[1].ranks["x"] == 2
    with pytest.raises(ValueError):
        reciprocal_rank_fusion({"x": ["a"]}, k=0)


def test_hash_embedder_is_deterministic_unit_length_and_process_stable():
    emb = HashEmbedder(64)
    out = asyncio.run(emb.embed_documents(["Rotate the staging database credentials monthly"]))
    vec = out.vectors[0]
    assert out.model_id == "hash-v1-64" and out.dimensions == 64
    assert math.sqrt(sum(x * x for x in vec)) == pytest.approx(1.0)
    assert vec == asyncio.run(emb.embed_queries(["Rotate the staging database credentials monthly"])).vectors[0]
    code = (
        "import asyncio;from sparkle.search import HashEmbedder;"
        "print(asyncio.run(HashEmbedder(64).embed_documents(['Rotate the staging database "
        "credentials monthly'])).vectors[0][:4])"
    )
    env = {"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "random"}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert proc.stdout.strip() == str(vec[:4])


class _FakeInterface:
    def __init__(self, model_id="m1", dims=4, drift=False, short=False):
        self.calls, self.model_id, self.dims, self.drift, self.short = [], model_id, dims, drift, short

    async def embed_texts(self, texts, model_id=None):
        self.calls.append(list(texts))
        mid = self.model_id if not (self.drift and len(self.calls) > 1) else "other"
        n = len(texts) - 1 if self.short else len(texts)

        class R:
            pass

        r = R()
        r.model_id, r.dimensions, r.vectors = mid, self.dims, [[1.0] * self.dims for _ in range(n)]
        return r


def test_gateway_embedder_applies_prefixes_and_batches():
    fake = _FakeInterface()
    emb = GatewayEmbedder(fake, document_prefix="doc: ", query_prefix="q: ", batch_size=2)
    out = asyncio.run(emb.embed_documents(["a", "b", "c"]))
    assert fake.calls == [["doc: a", "doc: b"], ["doc: c"]]
    assert out.model_id == "m1" and len(out.vectors) == 3
    asyncio.run(emb.embed_queries(["x"]))
    assert fake.calls[-1] == ["q: x"]


def test_gateway_embedder_rejects_drift_short_and_failures():
    with pytest.raises(EmbeddingError):
        asyncio.run(GatewayEmbedder(_FakeInterface(drift=True), batch_size=1).embed_documents(["a", "b"]))
    with pytest.raises(EmbeddingError):
        asyncio.run(GatewayEmbedder(_FakeInterface(short=True)).embed_documents(["a", "b"]))

    class Boom:
        async def embed_texts(self, texts, model_id=None):
            raise RuntimeError("secret provider detail")

    with pytest.raises(EmbeddingError) as err:
        asyncio.run(GatewayEmbedder(Boom()).embed_documents(["a"]))
    assert "secret provider detail" not in str(err.value)
