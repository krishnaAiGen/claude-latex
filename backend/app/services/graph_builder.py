"""Knowledge-graph builder for the research "Visualize papers" feature.

Builds a graph over a project's indexed papers:

  • nodes  — one per paper (title, year, citations, cluster, degree, flags)
  • edges  — two kinds, both toggleable in the UI:
       - "similarity": cosine of abstract embeddings, top-k per node above a
         threshold (deterministic, no LLM);
       - "citation": directed "A cites B" links resolved from Semantic Scholar
         references and matched back to the library by DOI/title (best-effort).
  • clusters — k-means over the embeddings, then ONE LLM call to name each
    cluster with a human-readable theme + colour (the only LLM call in a build).

Deterministic analytics (degree/hub/isolated/gaps) are pure numpy/graph math.
Per-edge "explain" and cluster→lit-review "outline" are separate, on-demand LLM
calls handled by dedicated functions and cached back into the stored graph JSON.

Cost per build: 1 embedding request (new papers only) + 1 label LLM call.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re

import numpy as np
from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.orm import undefer
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.research import (
    ResearchPaper,
    ResearchConversationGraph,
    ResearchConversationPaper,
)

logger = logging.getLogger("graph_builder")
logger.setLevel(logging.INFO)

# Palette used when the LLM omits a colour for a cluster (kept colour-blind-ish).
_FALLBACK_COLORS = [
    "#6366f1", "#ec4899", "#f59e0b", "#10b981", "#3b82f6",
    "#ef4444", "#8b5cf6", "#14b8a6", "#f97316", "#84cc16",
]

# Tunables — chosen so a ~50-paper library renders as a readable graph, not a hairball.
_TOP_K = 4          # similarity edges kept per node
_SIM_THRESHOLD = 0.62   # minimum cosine to draw a similarity edge


def _client() -> AsyncOpenAI:
    return AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)


def _embed_text(paper: ResearchPaper) -> str:
    parts = [paper.title or ""]
    if paper.abstract:
        parts.append(paper.abstract)
    return "\n\n".join(parts).strip()[:8000]


def _fingerprint(papers: list[ResearchPaper]) -> str:
    joined = ",".join(sorted(str(p.id) for p in papers))
    return hashlib.sha256(joined.encode()).hexdigest()


async def _load_papers(
    db: AsyncSession, project_id: str, conversation_id: str
) -> list[ResearchPaper]:
    """The papers visible in ONE chat. Each chat has its own collection, so each gets
    its own graph — hashing this set means the cache goes stale correctly when links
    change, with no extra bookkeeping."""
    link = select(ResearchConversationPaper.paper_id).where(
        ResearchConversationPaper.conversation_id == conversation_id
    )
    result = await db.execute(
        select(ResearchPaper)
        .where(ResearchPaper.project_id == project_id, ResearchPaper.id.in_(link))
        .options(undefer(ResearchPaper.abstract_embedding))  # graph needs the vectors
    )
    return list(result.scalars().all())


# ─── Cache read + staleness ──────────────────────────────────────────────────

async def get_cached_graph(db: AsyncSession, project_id: str, conversation_id: str) -> dict:
    """Return {graph, exists, stale, paper_count}. `stale` is True when the live
    paper set no longer matches the fingerprint the graph was built from."""
    papers = await _load_papers(db, project_id, conversation_id)
    live_fp = _fingerprint(papers)
    row = await db.get(ResearchConversationGraph, conversation_id)
    if row is None:
        return {"graph": None, "exists": False, "stale": len(papers) > 0, "paper_count": len(papers)}
    graph = json.loads(row.graph_json)
    return {
        "graph": graph,
        "exists": True,
        "stale": row.fingerprint != live_fp,
        "paper_count": len(papers),
        "built_at": row.built_at.isoformat() if row.built_at else None,
    }


# ─── Embeddings (incremental) ────────────────────────────────────────────────

async def _ensure_embeddings(db: AsyncSession, papers: list[ResearchPaper]) -> None:
    """Embed any paper missing a cached abstract_embedding, in one batched call,
    and persist the vectors so future rebuilds skip them."""
    todo = [p for p in papers if not p.abstract_embedding]
    if not todo:
        return
    texts = [_embed_text(p) for p in todo]
    client = _client()
    vectors: list[list[float]] = []
    for i in range(0, len(texts), 100):
        resp = await client.embeddings.create(model=settings.embed_model, input=texts[i : i + 100])
        vectors.extend([e.embedding for e in resp.data])
    for p, vec in zip(todo, vectors):
        p.abstract_embedding = vec
    await db.flush()
    logger.info("[GRAPH] embedded %d new papers", len(todo))


# ─── Similarity edges + clustering (numpy) ───────────────────────────────────

def _matrix(papers: list[ResearchPaper]) -> np.ndarray:
    vecs = np.array([p.abstract_embedding for p in papers], dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return vecs / norms


def _similarity_edges(papers: list[ResearchPaper], unit: np.ndarray) -> list[dict]:
    n = len(papers)
    if n < 2:
        return []
    sim = unit @ unit.T
    np.fill_diagonal(sim, -1.0)
    seen: set[tuple[int, int]] = set()
    edges: list[dict] = []
    for i in range(n):
        order = np.argsort(-sim[i])[:_TOP_K]
        for j in order:
            score = float(sim[i, j])
            if score < _SIM_THRESHOLD:
                continue
            key = (min(i, j), max(i, j))
            if key in seen:
                continue
            seen.add(key)
            edges.append({
                "source": str(papers[key[0]].id),
                "target": str(papers[key[1]].id),
                "type": "similarity",
                "weight": round(score, 3),
            })
    return edges


def _kmeans(unit: np.ndarray, k: int, iters: int = 25) -> np.ndarray:
    """Tiny deterministic k-means (cosine space, unit vectors). Seeds are spread
    across the set by index so runs are reproducible without Math.random."""
    n = unit.shape[0]
    seeds = np.linspace(0, n - 1, k).astype(int)
    centroids = unit[seeds].copy()
    labels = np.zeros(n, dtype=int)
    for _ in range(iters):
        dist = unit @ centroids.T  # cosine similarity to each centroid
        new_labels = np.argmax(dist, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            members = unit[labels == c]
            if len(members):
                v = members.mean(axis=0)
                nrm = np.linalg.norm(v)
                centroids[c] = v / nrm if nrm else centroids[c]
    return labels


def _cluster(papers: list[ResearchPaper], unit: np.ndarray) -> list[int]:
    n = len(papers)
    if n <= 2:
        return [0] * n
    k = max(2, min(8, round((n / 2) ** 0.5)))
    return _kmeans(unit, k).tolist()


# ─── Citation edges (best-effort, external) ──────────────────────────────────

def _norm_title(t: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


async def _citation_edges(papers: list[ResearchPaper]) -> list[dict]:
    """Resolve intra-library "A cites B" edges via Semantic Scholar references.
    Best-effort and bounded: any failure yields no citation edges (similarity
    still stands). Matches references to library papers by DOI, then by title."""
    from app.services.paper_search import _ss_throttle

    import httpx

    by_doi = {(p.doi or "").lower().strip(): str(p.id) for p in papers if p.doi}
    by_title = {_norm_title(p.title): str(p.id) for p in papers if p.title}
    ids_with_doi = [p for p in papers if p.doi]
    if not ids_with_doi:
        return []

    headers = {}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    edges: list[dict] = []
    seen: set[tuple[str, str]] = set()
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            # Batch endpoint: resolve references for up to 100 papers in one call.
            body = {"ids": [f"DOI:{p.doi}" for p in ids_with_doi[:100]]}
            await _ss_throttle()
            resp = await http.post(
                "https://api.semanticscholar.org/graph/v1/paper/batch",
                params={"fields": "references.externalIds,references.title"},
                json=body,
                headers=headers,
            )
            if resp.status_code != 200:
                logger.info("[GRAPH] citation batch non-200: %s", resp.status_code)
                return []
            rows = resp.json()
        for src_paper, row in zip(ids_with_doi[:100], rows or []):
            if not row:
                continue
            src_id = str(src_paper.id)
            for ref in row.get("references") or []:
                ext = ref.get("externalIds") or {}
                ref_doi = (ext.get("DOI") or "").lower().strip()
                tgt_id = by_doi.get(ref_doi) or by_title.get(_norm_title(ref.get("title")))
                if not tgt_id or tgt_id == src_id:
                    continue
                key = (src_id, tgt_id)
                if key in seen:
                    continue
                seen.add(key)
                edges.append({"source": src_id, "target": tgt_id, "type": "citation", "weight": 1.0})
    except Exception:
        logger.warning("[GRAPH] citation edge resolution failed", exc_info=True)
        return []
    logger.info("[GRAPH] resolved %d citation edges", len(edges))
    return edges


# ─── Cluster labelling + graph analysis (the one build-time LLM call) ─────────

async def _label_and_analyze(
    groups: dict[int, list[str]],
    hub_titles: list[str],
    gap_pairs: list[dict],
    edge_counts: dict,
) -> tuple[dict, str, dict]:
    """One LLM call → per-cluster {label, color, summary} PLUS a short narrative
    analysis of how the papers connect (themes, hubs, gaps). Returns
    (clusters_map, analysis, usage). Falls back to generic labels on failure."""
    payload = [
        {"cluster": c, "titles": titles[:12]}
        for c, titles in sorted(groups.items())
    ]
    context = {
        "clusters": payload,
        "most_connected_papers": hub_titles,
        "weakly_connected_theme_pairs": gap_pairs,
        "edge_counts": edge_counts,
    }
    prompt = (
        "You are analysing a researcher's paper library, rendered as a knowledge graph "
        "(nodes = papers, edges = abstract similarity or citations, colours = thematic clusters).\n\n"
        "Do TWO things and return ONLY JSON:\n"
        "1. For EACH cluster, give a short thematic label (2-5 words), a one-sentence summary of "
        "what unifies its papers, and a distinct hex colour.\n"
        "2. Write a 3-5 sentence 'analysis' for the reader explaining how the papers connect: name "
        "the main themes, point out the most-connected (hub) papers and why they may be central, and "
        "note any weakly-connected theme pairs as possible research gaps. Be concrete and reference "
        "the themes by the labels you assigned.\n\n"
        "JSON shape: {\"clusters\": [{\"cluster\": <int>, \"label\": \"...\", \"summary\": \"...\", "
        "\"color\": \"#rrggbb\"}], \"analysis\": \"...\"}\n\n"
        f"Data:\n{json.dumps(context, ensure_ascii=False)}"
    )
    usage = {"input": 0, "output": 0}
    result: dict = {}
    analysis = ""
    try:
        client = _client()
        resp = await client.chat.completions.create(
            model=settings.light_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            response_format={"type": "json_object"},
        )
        if resp.usage:
            usage = {"input": resp.usage.prompt_tokens or 0, "output": resp.usage.completion_tokens or 0}
        parsed = json.loads(resp.choices[0].message.content or "{}")
        analysis = (parsed.get("analysis") or "").strip()
        for item in parsed.get("clusters", []):
            cid = int(item.get("cluster"))
            result[cid] = {
                "label": (item.get("label") or f"Cluster {cid + 1}").strip(),
                "summary": (item.get("summary") or "").strip(),
                "color": (item.get("color") or "").strip(),
            }
    except Exception:
        logger.warning("[GRAPH] cluster labelling failed — falling back to generic labels", exc_info=True)

    # Fill gaps / assign fallback colours deterministically.
    out: dict[int, dict] = {}
    for idx, cid in enumerate(sorted(groups.keys())):
        info = result.get(cid, {})
        color = info.get("color") or _FALLBACK_COLORS[idx % len(_FALLBACK_COLORS)]
        if not re.match(r"^#[0-9a-fA-F]{6}$", color):
            color = _FALLBACK_COLORS[idx % len(_FALLBACK_COLORS)]
        out[cid] = {
            "id": cid,
            "label": info.get("label") or f"Cluster {cid + 1}",
            "summary": info.get("summary", ""),
            "color": color,
            "size": len(groups[cid]),
        }
    return out, analysis, usage


# ─── Assembly ────────────────────────────────────────────────────────────────

def _annotate_metrics(nodes: list[dict], edges: list[dict], cluster_ids: list[int]) -> dict:
    """Degree, hub/isolated flags, and inter-cluster gap detection — pure math.
    Mutates nodes in place; returns {gaps:[{a,b}], hub_threshold} with gaps as
    cluster-id pairs (labels are grafted on later, after the cluster labels exist)."""
    degree: dict[str, int] = {n["id"]: 0 for n in nodes}
    for e in edges:
        degree[e["source"]] = degree.get(e["source"], 0) + 1
        degree[e["target"]] = degree.get(e["target"], 0) + 1
    degs = sorted(degree.values())
    hub_cut = degs[int(len(degs) * 0.9)] if degs else 0
    for n in nodes:
        d = degree.get(n["id"], 0)
        n["degree"] = d
        n["isolated"] = d == 0
        n["hub"] = d > 0 and d >= max(hub_cut, 3)

    # Gaps: cluster pairs with no connecting edges = candidate research gaps.
    node_cluster = {n["id"]: n["cluster"] for n in nodes}
    pair_counts: dict[tuple[int, int], int] = {}
    for e in edges:
        ca, cb = node_cluster.get(e["source"]), node_cluster.get(e["target"])
        if ca is None or cb is None or ca == cb:
            continue
        pair_counts[(min(ca, cb), max(ca, cb))] = pair_counts.get((min(ca, cb), max(ca, cb)), 0) + 1
    gaps = []
    for i in range(len(cluster_ids)):
        for j in range(i + 1, len(cluster_ids)):
            a, b = cluster_ids[i], cluster_ids[j]
            if pair_counts.get((min(a, b), max(a, b)), 0) == 0:
                gaps.append({"a": a, "b": b})
    return {"gaps": gaps[:10], "hub_threshold": hub_cut}


async def build_graph(db: AsyncSession, project_id: str, conversation_id: str) -> tuple[dict, dict]:
    """Build (or rebuild) and persist the graph. Returns (graph, usage)."""
    papers = await _load_papers(db, project_id, conversation_id)
    if not papers:
        graph = {"nodes": [], "edges": [], "clusters": [], "meta": {"empty": True}}
        await _upsert(db, project_id, conversation_id, papers, graph)
        return graph, {"input": 0, "output": 0}

    await _ensure_embeddings(db, papers)
    unit = _matrix(papers)
    cluster_labels = _cluster(papers, unit)
    sim_edges = _similarity_edges(papers, unit)
    cit_edges = await _citation_edges(papers)
    edges = sim_edges + cit_edges
    edge_counts = {"similarity": len(sim_edges), "citation": len(cit_edges)}

    # Nodes first (no colour yet) so metrics can flag hubs/isolated before labelling.
    nodes = []
    for p, c in zip(papers, cluster_labels):
        nodes.append({
            "id": str(p.id),
            "title": p.title,
            "authors": p.authors,
            "year": p.year,
            "venue": p.venue,
            "citations": p.citations,
            "has_abstract": bool(p.abstract),
            "cluster": int(c),
        })
    cluster_ids = sorted(set(int(c) for c in cluster_labels))
    meta = _annotate_metrics(nodes, edges, cluster_ids)
    hub_titles = [n["title"] for n in sorted(nodes, key=lambda n: -n["degree"]) if n["hub"]][:5]

    groups: dict[int, list[str]] = {}
    for n in nodes:
        groups.setdefault(n["cluster"], []).append(n["title"] or "Untitled")

    # The single build-time LLM call: cluster labels + colours + narrative analysis.
    clusters_map, analysis, usage = await _label_and_analyze(groups, hub_titles, meta["gaps"], edge_counts)

    for n in nodes:
        n["color"] = clusters_map[n["cluster"]]["color"]
    # Graft cluster labels onto the gap pairs for the sidebar.
    meta["gaps"] = [
        {"a": g["a"], "b": g["b"], "a_label": clusters_map[g["a"]]["label"], "b_label": clusters_map[g["b"]]["label"]}
        for g in meta["gaps"]
    ]
    meta["analysis"] = analysis
    meta["edge_counts"] = edge_counts

    graph = {
        "nodes": nodes,
        "edges": edges,
        "clusters": list(clusters_map.values()),
        "meta": meta,
    }
    await _upsert(db, project_id, conversation_id, papers, graph)
    return graph, usage


async def _upsert(
    db: AsyncSession, project_id: str, conversation_id: str,
    papers: list[ResearchPaper], graph: dict,
) -> None:
    row = await db.get(ResearchConversationGraph, conversation_id)
    blob = json.dumps(graph, ensure_ascii=False)
    fp = _fingerprint(papers)
    if row is None:
        db.add(ResearchConversationGraph(
            conversation_id=conversation_id, project_id=project_id, graph_json=blob, fingerprint=fp,
            paper_count=len(papers), embed_model=settings.embed_model, label_model=settings.light_model,
        ))
    else:
        row.graph_json = blob
        row.fingerprint = fp
        row.paper_count = len(papers)
        row.embed_model = settings.embed_model
        row.label_model = settings.light_model
    await db.commit()


# ─── On-demand: explain one edge ─────────────────────────────────────────────

async def explain_edge(
    db: AsyncSession, project_id: str, conversation_id: str, source_id: str, target_id: str
) -> tuple[str, dict]:
    """1 LLM call → why two papers relate. Cached back onto the edge in graph_json."""
    row = await db.get(ResearchConversationGraph, conversation_id)
    if row is None:
        raise ValueError("No graph built yet")
    graph = json.loads(row.graph_json)

    def _match(e):
        return {e["source"], e["target"]} == {source_id, target_id}

    edge = next((e for e in graph["edges"] if _match(e)), None)
    if edge is None:
        raise ValueError("Edge not found")
    if edge.get("explanation"):
        return edge["explanation"], {"input": 0, "output": 0}

    src = await db.get(ResearchPaper, source_id)
    tgt = await db.get(ResearchPaper, target_id)
    if not src or not tgt:
        raise ValueError("Paper not found")

    prompt = (
        "Two papers are linked in a research knowledge graph"
        + (" by a citation" if edge.get("type") == "citation" else f" by abstract similarity ({edge.get('weight')})")
        + ". In 1-2 sentences, explain concretely HOW they relate (shared problem, method, dataset, "
        "or one building on the other). Be specific; avoid generic phrasing.\n\n"
        f"Paper A: {src.title}\nAbstract: {(src.abstract or '(no abstract)')[:1500]}\n\n"
        f"Paper B: {tgt.title}\nAbstract: {(tgt.abstract or '(no abstract)')[:1500]}"
    )
    client = _client()
    resp = await client.chat.completions.create(
        model=settings.light_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.4,
    )
    text = (resp.choices[0].message.content or "").strip()
    usage = {"input": resp.usage.prompt_tokens or 0, "output": resp.usage.completion_tokens or 0} if resp.usage else {"input": 0, "output": 0}

    edge["explanation"] = text
    row.graph_json = json.dumps(graph, ensure_ascii=False)
    await db.commit()
    return text, usage


# ─── On-demand: cluster → lit-review outline ─────────────────────────────────

async def build_outline(db: AsyncSession, project_id: str, conversation_id: str) -> tuple[str, dict]:
    """1 LLM call → a literature-review outline organised by the graph's clusters,
    with each cluster's papers grouped under its section. Cached in graph meta."""
    row = await db.get(ResearchConversationGraph, conversation_id)
    if row is None:
        raise ValueError("No graph built yet")
    graph = json.loads(row.graph_json)

    # Draft once and reuse. Rebuilding the graph (on paper add/delete) writes a
    # fresh meta without `outline`, so this cache invalidates exactly then.
    cached = (graph.get("meta") or {}).get("outline")
    if cached:
        return cached, {"input": 0, "output": 0}

    clusters = {c["id"]: c for c in graph["clusters"]}
    grouped: dict[int, list[str]] = {}
    for n in graph["nodes"]:
        grouped.setdefault(n["cluster"], []).append(f"{n['title']} ({n.get('year') or 'n.d.'})")

    sections = [
        {"theme": clusters[cid]["label"], "summary": clusters[cid].get("summary", ""), "papers": titles}
        for cid, titles in sorted(grouped.items())
    ]
    prompt = (
        "Draft a literature-review outline from these thematic clusters of a researcher's papers. "
        "Order the sections logically (foundational → specific → open problems). For each section give "
        "a heading and 2-3 bullet points on what to synthesise, citing the papers by title. End with a "
        "short 'Gaps & open questions' section. Return clean Markdown.\n\n"
        f"{json.dumps(sections, ensure_ascii=False)}"
    )
    client = _client()
    resp = await client.chat.completions.create(
        model=settings.synth_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.5,
    )
    text = (resp.choices[0].message.content or "").strip()
    usage = {"input": resp.usage.prompt_tokens or 0, "output": resp.usage.completion_tokens or 0} if resp.usage else {"input": 0, "output": 0}

    graph.setdefault("meta", {})["outline"] = text
    row.graph_json = json.dumps(graph, ensure_ascii=False)
    await db.commit()
    return text, usage
