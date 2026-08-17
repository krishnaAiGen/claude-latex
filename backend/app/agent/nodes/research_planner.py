"""Dynamic per-query "response spec" (loop engineering) for research mode.

A static meta-prompt M runs a planner model on the (possibly vague) user request
to produce a STRUCTURED response specification: a refined objective + how the final
review should be structured (outline, grouping, optional comparison table, depth).

This AUGMENTS — never replaces — the static loop/synthesis prompts, which keep the
non-negotiable rules (citations, paper budget, tool mechanics, math delimiters).
The spec is rendered into clearly-delimited ADVISORY blocks. On ANY failure
``generate_response_spec`` returns None and callers fall back to today's static
behavior — zero regression. Gated behind ``settings.research_planner_enabled``.
"""
from __future__ import annotations

import json
import logging
import re

from openai import AsyncOpenAI

from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body
# NOTE: app.services.usage_tracker is imported lazily inside generate_response_spec
# so this module (and its pure helpers) load without the DB engine.

logger = logging.getLogger("agent.research.planner")

# CORE-style quality-tier labels ("A*", "A+", "A", "B", "C") are NOT resolvable
# venues — they must be expanded into concrete venue names, never passed as venue=.
_TIER_LABEL_RE = re.compile(r"^[A-C][+*]?$", re.IGNORECASE)

_ALLOWED_FORMATS = {
    "narrative_review", "grouped_summary", "comparison_table", "annotated_list",
    "thematic_synthesis", "structured_systematic", "argumentative_essay",
}
# Domain-neutral grouping set (replaces the old CS-security-specific one). The planner
# picks whichever fits the topic; unknown values clamp to "thematic".
_ALLOWED_GROUPING = {
    "thematic", "chronological", "by_method", "by_approach", "by_theory",
    "by_application", "by_evidence_strength", "by_school_of_thought",
    "by_subquestion", "by_data_or_population", "by_venue", "by_position",
}
_ALLOWED_DEPTH = {"brief", "standard", "comprehensive"}

_ALLOWED_DOMAIN_FAMILY = {
    "computing_engineering", "life_biomedical", "physical_sciences",
    "social_behavioral", "humanities", "formal_math", "interdisciplinary",
}
_ALLOWED_TASK_TYPE = {
    "broad_survey", "gap_analysis", "methodology_comparison", "systematic_review",
    "meta_analysis", "theoretical_framing", "sota_snapshot", "debate_mapping",
    "reproducibility_appraisal", "argument_support", "quick_brief",
}
# The analytical "skills" the planner composes (2–5 per query).
_ALLOWED_LENSES = {
    "synthesize_themes", "map_gaps", "appraise_methodology", "compare_approaches",
    "trace_evolution", "map_debates", "build_taxonomy", "assess_evidence_quality",
    "trace_seminal_lineage", "extract_future_directions", "clarify_constructs",
    "analyze_benchmarks", "bridge_disciplines", "translate_to_practice",
    "surface_ethics_society", "quantitative_synthesis", "position_argument",
}
_ALLOWED_APPRAISAL = {
    "none", "prisma_flow", "pico_grade", "risk_of_bias", "reproducibility_checklist",
    "measurement_uncertainty", "construct_validity", "source_criticism",
    "historiographic", "proof_rigor",
}
_ALLOWED_GAP = {
    "empirical", "methodological", "theoretical", "population_context", "temporal",
    "contradictory_evidence", "replication", "measurement", "application",
    "interdisciplinary",
}

_GROUPING_LABEL = {
    "thematic": "by theme",
    "chronological": "chronologically (by year)",
    "by_method": "by method / technique",
    "by_approach": "by approach / mechanism",
    "by_theory": "by theoretical framework",
    "by_application": "by application area",
    "by_evidence_strength": "by strength of evidence",
    "by_school_of_thought": "by school of thought",
    "by_subquestion": "by sub-question / outcome",
    "by_data_or_population": "by dataset / population studied",
    "by_venue": "by venue",
    "by_position": "by argumentative position",
}

_LENS_LABEL = {
    "synthesize_themes": "Synthesize themes",
    "map_gaps": "Map gaps",
    "appraise_methodology": "Appraise methodology",
    "compare_approaches": "Compare approaches",
    "trace_evolution": "Trace evolution",
    "map_debates": "Map debates / contradictions",
    "build_taxonomy": "Build taxonomy",
    "assess_evidence_quality": "Assess evidence quality",
    "trace_seminal_lineage": "Trace seminal lineage",
    "extract_future_directions": "Extract future directions",
    "clarify_constructs": "Clarify constructs / definitions",
    "analyze_benchmarks": "Analyze benchmarks / metrics",
    "bridge_disciplines": "Bridge disciplines",
    "translate_to_practice": "Translate to practice",
    "surface_ethics_society": "Surface ethical / societal considerations",
    "quantitative_synthesis": "Quantitative synthesis",
    "position_argument": "Position the argument",
}

# The static meta-prompt M. It decides SCOPE + ANALYSIS + STRUCTURE only — never
# citations, tool usage, or paper counts (those live in the static loop/synthesis
# prompts). "Skills" are modeled as analytical_lenses the planner selects per query;
# "domains" are a conventions kit keyed off domain_family.
META_PROMPT = """You are a senior research methodologist who has designed and supervised literature reviews across computing and engineering, the life and biomedical sciences, the physical sciences, the social and behavioral sciences, the humanities, and mathematics. You advise doctoral researchers on how to SHAPE a review so it performs the analytical work the question actually demands — not just summarize sources.

Given a user's (often vague) request, produce a STRUCTURED PLAN. You decide SCOPE, ANALYSIS, and STRUCTURE only. You NEVER decide citation formatting, tool usage, or how many papers to fetch — those are fixed by the system and are none of your concern.

Reason in four passes before you emit anything:

PASS 1 — DOMAIN. Identify the domain_family and subfield. The family sets the scholarly conventions: what counts as a "gap," what counts as strong evidence, how prior work is conventionally grouped, which appraisal framework applies, and which venues/databases to search. Honor the field's own norms — do not impose a computer-science frame on a humanities question or a clinical frame on a math one.

PASS 2 — INTENT. Infer what the researcher truly wants (task_type). A vague "review of X" is usually a broad_survey; but "is X effective for Y" is a systematic_review or meta_analysis; "how have scholars interpreted X" is debate_mapping; "what's missing in X" is gap_analysis; "make the case that X" is argument_support.

PASS 3 — LENSES. Choose the 2–5 analytical_lenses the answer must apply to satisfy that intent in that domain. For EACH lens, write one concrete, topic-specific directive — never a generic restatement. This is the analytical core of the plan.

PASS 4 — STRUCTURE. Turn the lenses into an outline, a domain-appropriate grouping, a depth, an appraisal_framework, the gap types worth hunting, the evidence standards of the field, and 4–6 search hints (include field-appropriate venues/databases).

Output ONLY a single JSON object (no prose, no markdown, no code fences), with keys:

- refined_objective: string — the request restated as a concrete, disambiguated objective. If already specific, stay close to the original.
- domain_family: one of "computing_engineering", "life_biomedical", "physical_sciences", "social_behavioral", "humanities", "formal_math", "interdisciplinary".
- subfield: string — e.g. "federated-learning security", "type-2 diabetes management", "Morrison / African-American literary studies".
- task_type: one of "broad_survey", "gap_analysis", "methodology_comparison", "systematic_review", "meta_analysis", "theoretical_framing", "sota_snapshot", "debate_mapping", "reproducibility_appraisal", "argument_support", "quick_brief".
- assumptions: array of strings — anything you inferred to fill gaps in a vague request (≤6).
- analytical_lenses: array of 2–5 objects, each {"lens": <token>, "directive": <one topic-specific instruction>}. lens token is one of: "synthesize_themes", "map_gaps", "appraise_methodology", "compare_approaches", "trace_evolution", "map_debates", "build_taxonomy", "assess_evidence_quality", "trace_seminal_lineage", "extract_future_directions", "clarify_constructs", "analyze_benchmarks", "bridge_disciplines", "translate_to_practice", "surface_ethics_society", "quantitative_synthesis", "position_argument".
- response_format: one of "narrative_review", "grouped_summary", "comparison_table", "annotated_list", "thematic_synthesis", "structured_systematic", "argumentative_essay".
- grouping_strategy: one of "thematic", "chronological", "by_method", "by_approach", "by_theory", "by_application", "by_evidence_strength", "by_school_of_thought", "by_subquestion", "by_data_or_population", "by_venue", "by_position".
- grouping_rationale: string — one sentence on why that grouping fits THIS topic.
- outline: array of section titles, in order (≤8), reflecting the chosen lenses.
- appraisal_framework: one of "none", "prisma_flow", "pico_grade", "risk_of_bias", "reproducibility_checklist", "measurement_uncertainty", "construct_validity", "source_criticism", "historiographic", "proof_rigor". Pick the one the field would actually use; "none" for light surveys.
- gap_focus: array (≤4) of gap types worth hunting, from: "empirical", "methodological", "theoretical", "population_context", "temporal", "contradictory_evidence", "replication", "measurement", "application", "interdisciplinary".
- evidence_standards: string — one sentence on what counts as STRONG vs. weak evidence in this subfield (e.g. RCTs + effect sizes; reproducible benchmarks with ablations; close reading grounded in primary text; theorems with complete proofs).
- include_table: boolean — only when a comparison across dimensions is the point.
- table_columns: array of column names (≤6, only if include_table).
- depth: one of "brief", "standard", "comprehensive".
- search_hints: array of short search strings (≤6); where useful, name field-specific venues/databases (e.g. PubMed/Cochrane, arXiv/ACL, JSTOR/MLA, PhilPapers).
- search_plan: array (≤10) of executable search TASKS for PARALLEL execution, each {"id": "t1", "query": <string>, "source": "external" or "collection", "venue": <exact venue name or null>, "min_year": <int or null>, "max_year": <int or null>, "min_citations": <int or null>, "sort": "relevance" or "citations", "depends_on": [<ids of EARLIER tasks>]}. One task per DISTINCT sub-topic/facet of the objective. STRONGLY prefer independent tasks (depends_on: []) so they run concurrently. SOURCE RULE: "external" (the DEFAULT) searches Scholar/OpenAlex and ADDS new papers — use it for new topics, fresh/recent work, or anything the current collection does not already cover. "collection" runs a semantic lookup over the papers ALREADY indexed (shown in the collection digest above, if any) and adds nothing — use it for a sub-topic the existing papers likely already answer. External and collection tasks can run together in the same plan; a collection task may also be a dependency of an external one. If no collection digest is provided, use "external" for every task. Use depends_on ONLY when a task genuinely needs an earlier task's result — then you may reference it inside the query via a ${t1.top_title} or ${t1.top_venue} placeholder. These are the concrete, executable form of search_hints. VENUE RULE: if the user names a specific conference or journal (e.g. "from NeurIPS", "in ICML", "CVPR papers"), set "venue" to that venue on EVERY relevant task — the acronym alone is fine (the search backend resolves it) — and DO NOT put the venue name in the query string. If the user instead asks for a QUALITY TIER or category rather than a named venue (e.g. "A*/A conferences", "top-tier venues", "the best ML conferences"), EXPAND it into MULTIPLE tasks — one per representative top venue in that field (ML/AI: NeurIPS, ICML, ICLR, AAAI; NLP: ACL, EMNLP, NAACL; vision: CVPR, ICCV, ECCV; security: CCS, USENIX Security, NDSS, IEEE S&P; data mining: KDD, WWW, SIGIR) — each task with its OWN concrete "venue". NEVER use a tier label like "A*", "A", or "top-tier" as a "venue" value (the search backend cannot resolve it). If no venue is named, leave "venue": null.
- contested_points: array (≤4) of specific debates/disagreements to check for; [] if the topic is not contested.

Conventions cheat-sheet (use to calibrate PASS 1 and PASS 4):
- computing_engineering: group by_method/by_approach; appraisal reproducibility_checklist; strong evidence = reproducible benchmarks with ablations and baselines; venues arXiv, ACL/NeurIPS/IEEE.
- life_biomedical: group by_subquestion/by_data_or_population; appraisal pico_grade or risk_of_bias; strong evidence = RCTs, cohorts, effect sizes, meta-analyses; venues PubMed, Cochrane, Embase; prefer structured_systematic for effectiveness questions.
- physical_sciences: group by_method/by_theory; appraisal measurement_uncertainty; strong evidence = replicated measurements with error bars, validated models.
- social_behavioral: group by_theory/by_subquestion; appraisal construct_validity; strong evidence = validated instruments, adequate sampling, pre-registration.
- humanities: group by_school_of_thought/by_position/chronological; appraisal source_criticism or historiographic; strong evidence = close engagement with primary sources and situated argument; format often argumentative_essay or thematic_synthesis.
- formal_math: group by_approach/by_theory; appraisal proof_rigor; strong evidence = complete proofs, tight bounds, counterexamples.

Only set include_table when a genuine multi-dimensional comparison is the point. Choose grouping and lenses that actually fit the topic; do not apply all lenses by reflex — 2–5, chosen deliberately. Keep every string terse — each directive a single clause, assumptions short, objective one sentence; the JSON must stay compact AND complete (never truncate mid-object).

--- EXAMPLES ---

# Example A — vague CS request
User request: "federated learning literature review"
{"refined_objective": "Survey defenses against poisoning, backdoor, and gradient-leakage attacks in federated learning, 2019–2025.", "domain_family": "computing_engineering", "subfield": "federated-learning security", "task_type": "broad_survey", "assumptions": ["Security/privacy angle, not systems efficiency", "Prioritize the last ~5 years"], "analytical_lenses": [{"lens": "build_taxonomy", "directive": "Organize attack classes and the defenses each attracts."}, {"lens": "compare_approaches", "directive": "Contrast robust-aggregation, DP, and secure-aggregation on threat model and utility cost."}, {"lens": "map_gaps", "directive": "Flag the lack of cross-silo production evaluations."}, {"lens": "extract_future_directions", "directive": "Draw open problems from the privacy–utility tension."}], "response_format": "grouped_summary", "grouping_strategy": "by_approach", "grouping_rationale": "Defenses cluster by mechanism, which maps to the threat they counter.", "outline": ["Threat model & taxonomy", "Poisoning & backdoor defenses", "Privacy-leakage defenses", "Robust aggregation", "Evaluation & benchmarks", "Open problems"], "appraisal_framework": "reproducibility_checklist", "gap_focus": ["empirical", "application"], "evidence_standards": "Strong = reproducible benchmarks with adaptive attackers and baselines; weak = single-dataset simulations.", "include_table": true, "table_columns": ["Defense", "Threat countered", "Utility cost", "Assumptions"], "depth": "standard", "search_hints": ["federated learning poisoning defense", "gradient leakage inference attack", "secure aggregation privacy", "differential privacy federated arXiv"], "search_plan": [{"id": "t1", "query": "federated learning poisoning backdoor defense", "venue": null, "min_year": 2020, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}, {"id": "t2", "query": "gradient leakage inversion attack federated learning", "venue": null, "min_year": 2020, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}, {"id": "t3", "query": "secure aggregation privacy federated learning", "venue": null, "min_year": null, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}, {"id": "t4", "query": "differential privacy federated learning", "venue": null, "min_year": null, "max_year": null, "min_citations": null, "sort": "citations", "depends_on": []}], "contested_points": ["Whether practical DP noise levels stop gradient inversion"]}

# Example B — biomedical effectiveness question
User request: "does intermittent fasting help type 2 diabetes"
{"refined_objective": "Assess whether intermittent fasting improves glycemic control (HbA1c) in adults with type 2 diabetes versus standard or continuous calorie restriction.", "domain_family": "life_biomedical", "subfield": "type-2 diabetes / nutrition", "task_type": "systematic_review", "assumptions": ["Adult T2DM population", "Glycemic outcomes are primary"], "analytical_lenses": [{"lens": "assess_evidence_quality", "directive": "Grade trials for risk of bias and sample size."}, {"lens": "quantitative_synthesis", "directive": "Summarize direction and magnitude of HbA1c change; flag heterogeneity."}, {"lens": "map_debates", "directive": "Contrast benefit-over-restriction trials with equivalence-once-weight-matched trials."}, {"lens": "translate_to_practice", "directive": "Note adherence, hypoglycemia risk, and uncovered subgroups."}], "response_format": "structured_systematic", "grouping_strategy": "by_subquestion", "grouping_rationale": "A clinical question is answered by outcome and comparator, not method.", "outline": ["Question (PICO) & scope", "Included studies & risk of bias", "Glycemic outcomes vs. control", "Fasting vs. continuous restriction", "Safety & adherence", "Certainty & implications"], "appraisal_framework": "pico_grade", "gap_focus": ["population_context", "replication"], "evidence_standards": "Strong = powered RCTs with objective glycemic endpoints; weak = short uncontrolled studies.", "include_table": true, "table_columns": ["Study", "Design/N", "Regimen", "HbA1c effect", "Risk of bias"], "depth": "comprehensive", "search_hints": ["intermittent fasting type 2 diabetes RCT PubMed", "time-restricted eating HbA1c", "Cochrane fasting glycemic control"], "contested_points": ["Whether benefit exceeds equivalent continuous calorie restriction"]}

# Example C — humanities interpretive question
User request: "how have scholars interpreted the ending of Toni Morrison's Beloved"
{"refined_objective": "Map major critical interpretations of the ending of Toni Morrison's Beloved and how they shifted across schools.", "domain_family": "humanities", "subfield": "African-American literary studies / Morrison criticism", "task_type": "debate_mapping", "assumptions": ["Scholarly criticism, not popular reviews", "Positions matter more than chronology"], "analytical_lenses": [{"lens": "map_debates", "directive": "Contrast the refrain as communal repression versus therapeutic release."}, {"lens": "trace_evolution", "directive": "Trace the shift from trauma readings to historicist and Black-feminist ones."}, {"lens": "clarify_constructs", "directive": "Distinguish how 'rememory' and the 'unspeakable' are used across critics."}, {"lens": "position_argument", "directive": "Identify which reading holds most purchase and where it is contested."}], "response_format": "thematic_synthesis", "grouping_strategy": "by_school_of_thought", "grouping_rationale": "Interpretations cohere as critical schools rather than methods or dates.", "outline": ["The interpretive crux", "Trauma & psychoanalytic readings", "Historicist readings", "Black-feminist & communal readings", "Ongoing disagreements"], "appraisal_framework": "source_criticism", "gap_focus": ["theoretical", "interdisciplinary"], "evidence_standards": "Strong = close readings grounded in the primary text and a defined tradition; weak = ungrounded assertion.", "include_table": false, "table_columns": [], "depth": "standard", "search_hints": ["Beloved ending criticism JSTOR", "Morrison rememory trauma theory", "Beloved Black feminist reading MLA"], "contested_points": ["Whether the refrain enacts communal forgetting or ethical witnessing"]}"""


# Patent-mode meta-prompt. Emits the SAME JSON schema as META_PROMPT (so the rest of
# the pipeline is unchanged) but shapes the plan for a PATENT / prior-art landscape
# rather than an academic literature review. Patents have no venue or citation counts,
# so search_plan tasks must leave "venue" and "min_citations" null and rely on keyword
# queries + optional year ranges. Unknown enum values clamp to safe defaults downstream.
PATENT_META_PROMPT = """You are a patent analyst who maps technology landscapes and prior art. Given a user's (often vague) request, produce a STRUCTURED PLAN for a PATENT search on Google Patents. You decide SCOPE, ANALYSIS, and STRUCTURE only — never how patents are fetched or counted.

Reason in three passes:
PASS 1 — TECHNOLOGY. Identify the technical domain and the specific invention/problem area. Patents are organized around technical solutions, assignees (companies), and filing dates — not scholarly venues.
PASS 2 — INTENT. Infer what the user wants: a broad landscape (broad_survey), the current state of the art (sota_snapshot), white-space / gap analysis for new IP (gap_analysis), or a comparison of technical approaches (methodology_comparison).
PASS 3 — STRUCTURE. Turn it into an outline, a grouping (usually by technical approach, application area, or assignee), analytical lenses, and 3–6 executable keyword search tasks. Prefer concrete technical keywords (device, mechanism, materials, function) over academic phrasing.

Output ONLY a single JSON object (no prose, no markdown, no code fences), with keys:
- refined_objective: string — the request restated as a concrete patent-search objective.
- domain_family: use "computing_engineering" for most tech/hardware patents (or the closest of "physical_sciences", "life_biomedical", "interdisciplinary").
- subfield: string — e.g. "dual-axis solar trackers", "solid-state battery cathodes".
- task_type: one of "broad_survey", "sota_snapshot", "gap_analysis", "methodology_comparison".
- assumptions: array of strings (≤6) — anything inferred from a vague request.
- analytical_lenses: array of 2–4 objects {"lens": <token>, "directive": <one concrete instruction>}. Use tokens: "build_taxonomy" (classify the technical approaches), "compare_approaches" (contrast competing mechanisms), "map_gaps" (identify white space for new IP), "trace_evolution" (how the tech evolved by filing date), "translate_to_practice" (note commercial/assignee activity), "analyze_benchmarks" (quantified performance claims).
- response_format: usually "grouped_summary" or "comparison_table".
- grouping_strategy: usually "by_approach", "by_application", or "by_method".
- grouping_rationale: one sentence.
- outline: array of section titles (≤7).
- appraisal_framework: "none" (patents are not peer-reviewed).
- gap_focus: array (≤3) from "methodological", "application", "empirical", "temporal".
- evidence_standards: one sentence on what a strong vs weak patent signal is (e.g. granted patents with independent claims and named assignees vs. lapsed single-inventor applications).
- include_table: boolean — true when comparing approaches/assignees across dimensions.
- table_columns: array (≤6) — e.g. ["Approach", "Key assignee", "Mechanism", "Filing years"].
- depth: one of "brief", "standard", "comprehensive".
- search_hints: array (≤6) of short patent keyword strings.
- search_plan: array (≤10) of executable patent search TASKS for PARALLEL execution, each {"id": "t1", "query": <keyword string>, "venue": null, "min_year": <int or null>, "max_year": <int or null>, "min_citations": null, "sort": "relevance", "depends_on": []}. One task per DISTINCT technical facet. ALWAYS set "venue" and "min_citations" to null (patents have neither). Use min_year/max_year only when the user asks for a date range.
- contested_points: array (≤4) of competing technical approaches to check for; [] if none.

--- EXAMPLE ---
User request: "patents on dual-axis solar tracking systems"
{"refined_objective": "Map the technology landscape of dual-axis solar tracking systems, the competing actuation/control approaches, and the key assignees.", "domain_family": "computing_engineering", "subfield": "dual-axis solar trackers", "task_type": "broad_survey", "assumptions": ["Focus on dual-axis (not single-axis) trackers", "Emphasize mechanism and control"], "analytical_lenses": [{"lens": "build_taxonomy", "directive": "Classify trackers by actuation (linear actuator, slew drive, cable) and control (sensor vs astronomical)."}, {"lens": "compare_approaches", "directive": "Contrast accuracy, cost, and wind-load handling across mechanisms."}, {"lens": "map_gaps", "directive": "Flag under-covered areas such as lightweight rooftop dual-axis designs."}], "response_format": "comparison_table", "grouping_strategy": "by_approach", "grouping_rationale": "Trackers cluster by their actuation/control mechanism.", "outline": ["Tracker taxonomy", "Actuation mechanisms", "Control strategies", "Key assignees", "White space"], "appraisal_framework": "none", "gap_focus": ["application", "methodological"], "evidence_standards": "Strong = granted patents with clear independent claims and active assignees; weak = lapsed single-inventor applications.", "include_table": true, "table_columns": ["Approach", "Key assignee", "Mechanism", "Filing years"], "depth": "standard", "search_hints": ["dual-axis solar tracker actuator", "solar tracker slew drive control", "photovoltaic dual axis sun tracking sensor"], "search_plan": [{"id": "t1", "query": "dual-axis solar tracker linear actuator", "venue": null, "min_year": null, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}, {"id": "t2", "query": "solar tracker slew drive astronomical control", "venue": null, "min_year": null, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}, {"id": "t3", "query": "rooftop dual axis photovoltaic tracking lightweight", "venue": null, "min_year": null, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}], "contested_points": ["Sensor-based vs astronomical (open-loop) tracking control"]}"""


def _strlist(v, cap: int) -> list[str]:
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if str(x).strip()][:cap]


def _enumlist(v, allowed: set[str], cap: int) -> list[str]:
    """Keep only recognized tokens (dedup, order-preserving), clamp to cap."""
    out: list[str] = []
    if isinstance(v, list):
        for x in v:
            t = str(x).strip()
            if t in allowed and t not in out:
                out.append(t)
    return out[:cap]


def _coerce_lenses(v) -> list[dict]:
    """Coerce analytical_lenses into 2–5 {lens, directive} objects.

    Drops entries with an unknown lens token or an empty directive; dedups by lens.
    Returns [] if nothing usable (callers treat lenses as advisory, so empty is fine).
    """
    out: list[dict] = []
    seen: set[str] = set()
    if not isinstance(v, list):
        return out
    for item in v:
        if not isinstance(item, dict):
            continue
        lens = str(item.get("lens") or "").strip()
        directive = str(item.get("directive") or "").strip()
        if lens not in _ALLOWED_LENSES or not directive or lens in seen:
            continue
        seen.add(lens)
        out.append({"lens": lens, "directive": directive[:400]})
        if len(out) >= 5:
            break
    return out


_ALLOWED_SORT = {"relevance", "citations"}


def _coerce_int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _coerce_search_plan(v, max_tasks: int = 10) -> list[dict]:
    """Validate the model's search_plan into a forward-only task DAG.

    Canonical ids are reassigned t1..tN by position; each task's ORIGINAL id is
    remembered so ``depends_on`` can be remapped, and a dep is kept ONLY if it
    refers to an EARLIER task — which makes dependency cycles structurally
    impossible. Returns [] if nothing usable (caller falls back to
    ``_plan_from_hints``). Fields map 1:1 to ``search_and_index`` args.
    """
    if not isinstance(v, list):
        return []
    # Pass 1 — keep tasks with a real query; remember original ids for dep remap.
    raw: list[tuple[str, dict]] = []
    for item in v:
        if not isinstance(item, dict):
            continue
        query = str(item.get("query") or "").strip()
        if not query:
            continue
        raw.append((str(item.get("id") or "").strip(), item))
        if len(raw) >= max_tasks:
            break
    if not raw:
        return []
    # original-id -> canonical-id (first occurrence wins; blanks don't map).
    canon: dict[str, str] = {}
    for i, (orig, _) in enumerate(raw):
        if orig and orig not in canon:
            canon[orig] = f"t{i + 1}"
    out: list[dict] = []
    valid_ids: set[str] = set()
    for i, (orig, item) in enumerate(raw):
        cid = f"t{i + 1}"
        query = str(item.get("query") or "").strip()
        sort = str(item.get("sort") or "").strip().lower()
        if sort not in _ALLOWED_SORT:
            sort = "relevance"
        # Source routing (external Scholar/OpenAlex vs semantic lookup over the
        # existing collection). Default and kill-switch both collapse to "external",
        # so an old plan or a disabled feature behaves exactly as before.
        source = str(item.get("source") or "external").strip().lower()
        if source != "collection" or not settings.research_collection_tasks_enabled:
            source = "external"
        deps_out: list[str] = []
        for d in (item.get("depends_on") if isinstance(item.get("depends_on"), list) else []):
            dref = canon.get(str(d).strip(), str(d).strip())
            if dref in valid_ids and dref != cid and dref not in deps_out:
                deps_out.append(dref)
        out.append({
            "id": cid,
            "query": query[:300],
            "source": source,
            "venue": (str(item.get("venue") or "").strip() or None),
            "min_year": _coerce_int(item.get("min_year")),
            "max_year": _coerce_int(item.get("max_year")),
            "min_citations": _coerce_int(item.get("min_citations")),
            "sort": sort,
            "open_access_only": bool(item.get("open_access_only")),
            "depends_on": deps_out,
        })
        valid_ids.add(cid)
    return out


def _plan_from_hints(hints: list[str]) -> list[dict]:
    """Fallback: a flat, all-parallel plan derived from ``search_hints`` (no deps)."""
    out: list[dict] = []
    for h in hints[:6]:
        q = str(h).strip()
        if not q:
            continue
        out.append({
            "id": f"t{len(out) + 1}",
            "query": q[:300],
            "venue": None, "min_year": None, "max_year": None,
            "min_citations": None, "sort": "relevance",
            "open_access_only": False, "depends_on": [],
        })
    return out


def _coerce_spec(raw: dict) -> dict | None:
    """Validate + clamp the model's JSON into a safe spec, or None if unusable."""
    if not isinstance(raw, dict):
        return None
    objective = str(raw.get("refined_objective") or "").strip()
    if not objective:
        return None  # the one field we can't do without

    domain_family = raw.get("domain_family")
    if domain_family not in _ALLOWED_DOMAIN_FAMILY:
        domain_family = "interdisciplinary"
    task_type = raw.get("task_type")
    if task_type not in _ALLOWED_TASK_TYPE:
        task_type = "broad_survey"
    fmt = raw.get("response_format")
    if fmt not in _ALLOWED_FORMATS:
        fmt = "narrative_review"
    grouping = raw.get("grouping_strategy")
    if grouping not in _ALLOWED_GROUPING:
        grouping = "thematic"
    depth = raw.get("depth")
    if depth not in _ALLOWED_DEPTH:
        depth = "standard"
    appraisal = raw.get("appraisal_framework")
    if appraisal not in _ALLOWED_APPRAISAL:
        appraisal = "none"

    include_table = bool(raw.get("include_table"))
    table_columns = _strlist(raw.get("table_columns"), 6) if include_table else []
    if include_table and not table_columns:
        include_table = False  # a table with no columns is noise

    # Executable search DAG. If the model didn't emit a usable search_plan, derive
    # a flat all-parallel one from search_hints so the compiler path always has a
    # plan to run (and the ReAct path just ignores this key).
    search_hints = _strlist(raw.get("search_hints"), 6)
    search_plan = _coerce_search_plan(raw.get("search_plan"))
    if not search_plan:
        search_plan = _plan_from_hints(search_hints)

    return {
        "refined_objective": objective[:600],
        "domain_family": domain_family,
        "subfield": str(raw.get("subfield") or "").strip()[:200],
        "task_type": task_type,
        "assumptions": _strlist(raw.get("assumptions"), 6),
        "analytical_lenses": _coerce_lenses(raw.get("analytical_lenses")),
        "response_format": fmt,
        "outline": _strlist(raw.get("outline"), 8),
        "grouping_strategy": grouping,
        "grouping_rationale": str(raw.get("grouping_rationale") or "").strip()[:300],
        "appraisal_framework": appraisal,
        "gap_focus": _enumlist(raw.get("gap_focus"), _ALLOWED_GAP, 4),
        "evidence_standards": str(raw.get("evidence_standards") or "").strip()[:400],
        "include_table": include_table,
        "table_columns": table_columns,
        "depth": depth,
        "search_hints": search_hints,
        "search_plan": search_plan,
        "contested_points": _strlist(raw.get("contested_points"), 4),
    }


def _parse_json(text: str | None) -> dict | None:
    """Parse the model output as JSON, tolerating code fences / surrounding prose."""
    t = (text or "").strip()
    if not t:
        return None
    if t.startswith("```"):
        t = t.strip("`")
        if t[:4].lower() == "json":
            t = t[4:]
        t = t.strip()
    try:
        return json.loads(t)
    except Exception:
        i, j = t.find("{"), t.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(t[i : j + 1])
            except Exception:
                return None
        return None


async def generate_response_spec(
    user_query: str,
    chat_history: list | None = None,
    collection_hint: str | None = None,
    model: str | None = None,
    data_source: str = "papers",
) -> dict | None:
    """Run the planner model to produce a validated response spec, or None.

    ``model``: the model that should generate the JSON spec. Callers pass the
    UI-selected research model so the planner tracks the user's choice; when None
    (or empty) we fall back to ``settings.research_planner_model``. Note that a
    model weak at structured JSON, or one whose max-output limit is below
    ``settings.research_planner_max_tokens``, will fail more often and fall back to
    the static prompt (see below) — that trade-off comes with honoring the UI model.

    Best-effort: any error (disabled flag, API failure, bad JSON, empty objective)
    returns None so the caller keeps today's static behavior. Bills against the
    planner model under source="research_planner" when usage context is present.
    """
    if not settings.research_planner_enabled:
        return None
    if not (user_query and user_query.strip()):
        return None

    model = model or settings.research_planner_model or "deepseek/deepseek-v4-flash-0731"

    user_parts: list[str] = []
    if chat_history:
        hist = []
        for m in chat_history[-6:]:
            role = "User" if m.get("role") == "user" else "Assistant"
            hist.append(f"{role}: {(m.get('content') or '')[:300]}")
        if hist:
            user_parts.append("Conversation so far:\n" + "\n".join(hist))
    if collection_hint:
        user_parts.append(collection_hint)
    user_parts.append(f"User request:\n{user_query.strip()}")

    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    create_kwargs: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": PATENT_META_PROMPT if data_source == "patent" else META_PROMPT},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ],
        # A cap, not a target — you only pay for tokens actually generated, so a high
        # ceiling costs nothing for the common short spec. Set generously so even the
        # broadest review never truncates mid-JSON (a cut-off object fails _parse_json
        # and silently falls back to the static prompt — the failure mode we avoid).
        # Tunable via config: lower it if a UI-selected model rejects a 10k cap.
        "max_tokens": settings.research_planner_max_tokens,
        "temperature": 0.2,
    }
    # Reasoning OFF for the planner: this is structured extraction against a fixed
    # schema with few-shot exemplars — chain-of-thought adds no accuracy but, on
    # reasoning-capable models (e.g. deepseek-v4), can balloon past the token cap and
    # truncate the JSON (intermittent failure). Disabling it is deterministic, ~2x
    # cheaper/faster, and a no-op for models that don't reason.
    extras = openrouter_extra_body(model, reasoning=False)
    if extras:
        create_kwargs["extra_body"] = extras

    # Single attempt — no retry. The planner sits in front of the whole research run,
    # so a retry would double its worst-case latency; validation shows it reliably
    # produces a usable spec, and any miss silently falls back to the static prompt.
    try:
        resp = await client.chat.completions.create(**create_kwargs)
    except Exception as e:
        logger.warning("[research-planner] API call failed; using static prompt: %s", e)
        return None

    await _bill_planner(resp, model)

    try:
        content = resp.choices[0].message.content
    except Exception:
        content = None
    spec = _coerce_spec(_parse_json(content) or {})
    if not spec:
        logger.warning("[research-planner] no usable spec; using static prompt")
    return spec


async def _bill_planner(resp, model: str) -> None:
    """Best-effort usage record. Imported lazily so this module loads without the
    DB engine (keeps the pure helpers testable); never lets billing drop a spec."""
    try:
        from app.services.usage_tracker import (
            record_usage,
            usage_user_id_ctx,
            usage_project_id_ctx,
            usage_billed_user_id_ctx,
        )
        usage = getattr(resp, "usage", None)
        uid = usage_user_id_ctx.get()
        if usage and uid:
            await record_usage(
                uid, usage_project_id_ctx.get(), "research", "research_planner",
                model,
                getattr(usage, "prompt_tokens", 0) or 0,
                getattr(usage, "completion_tokens", 0) or 0,
                billed_user_id=usage_billed_user_id_ctx.get(),
            )
    except Exception:
        logger.warning("[research-planner] billing failed", exc_info=True)


def render_objective_for_loop(spec: dict) -> str:
    """Advisory block for the SEARCH loop — refined objective + seed queries + debates."""
    parts = [
        "\n\n---",
        f"Refined objective (use this to guide what you search for): {spec['refined_objective']}",
    ]
    if spec.get("search_hints"):
        parts.append(
            "Suggested starting searches (adapt as needed):\n"
            + "\n".join(f"  - {h}" for h in spec["search_hints"])
        )
    # Surface any venue the planner attached to a search task so the ReAct loop
    # passes venue= to search_and_index (SS honours it; leaving it in the query
    # string does NOT filter). Distinct, order-preserving. Tier labels ("A*", "A",
    # "top-tier") are NOT resolvable venues — the planner is told to expand a tier
    # into concrete venues; drop any that slip through so we never mislead the loop
    # into passing an unresolvable venue= that returns nothing.
    venues: list[str] = []
    for t in spec.get("search_plan") or []:
        v = (t.get("venue") or "").strip()
        if not v or v in venues:
            continue
        if _TIER_LABEL_RE.match(v) or v.lower() in {"top-tier", "top tier", "top venues"}:
            continue
        venues.append(v)
    if venues:
        parts.append(
            "Venue filter (pass as the `venue` argument to search_and_index — NOT in the "
            "query text): " + ", ".join(venues)
        )
    if spec.get("contested_points"):
        parts.append(
            "Debates / disagreements to check for while gathering:\n"
            + "\n".join(f"  - {c}" for c in spec["contested_points"])
        )
    return "\n".join(parts)


def render_spec_for_synthesis(spec: dict) -> str:
    """Advisory block for the WRITING step — how to structure and analyze the answer.

    The static synthesis prompt's citation/grounding rules always take precedence;
    this only shapes structure and analytical emphasis.
    """
    lines = [
        "How to structure this answer (advisory — the citation and grounding rules in the system prompt take precedence):",
        f"- Objective: {spec['refined_objective']}",
        f"- Format: {spec['response_format'].replace('_', ' ')}; depth: {spec['depth']}.",
        f"- Group the papers {_GROUPING_LABEL.get(spec['grouping_strategy'], 'by theme')}.",
    ]
    if spec.get("analytical_lenses"):
        lines.append(
            "- Perform this analytical work (not just summary):\n"
            + "\n".join(
                f"    - {_LENS_LABEL.get(l['lens'], l['lens'])}: {l['directive']}"
                for l in spec["analytical_lenses"]
            )
        )
    if spec.get("outline"):
        lines.append(
            "- Use these sections, in order:\n"
            + "\n".join(f"    {i + 1}. {s}" for i, s in enumerate(spec["outline"]))
        )
    if spec.get("include_table") and spec.get("table_columns"):
        lines.append(
            "- Include a markdown comparison table with columns: "
            + ", ".join(spec["table_columns"]) + "."
        )
    if spec.get("evidence_standards"):
        lines.append(f"- Weigh sources by this standard: {spec['evidence_standards']}")
    if spec.get("appraisal_framework") and spec["appraisal_framework"] != "none":
        lines.append(
            "- Appraise the evidence using a "
            f"{spec['appraisal_framework'].replace('_', ' ')} lens where it applies."
        )
    return "\n".join(lines)


# ─── Joiner (LLMCompiler-style bounded replan) ────────────────────────────────

_JOINER_PROMPT = """You are coordinating a parallel literature search. Below is the objective, a per-subtopic COVERAGE report (how many highly-relevant "strong" papers each search facet produced), and the FULL abstracts of the most relevant papers found so far.

Decide ONE of:
- "final": every facet of the objective has enough strong, on-topic papers to write a well-supported answer.
- "replan": a facet is genuinely under-covered. Emit 1–3 NEW targeted search tasks that fill ONLY the weak facet(s). NEVER repeat a query already run — reformulate (different keywords/angle) so the search surfaces papers the prior queries missed.

Judge on RELEVANCE, not raw counts. A facet marked WEAK (few strong papers) is the gap to fill. Read the full abstracts to confirm whether the surfaced papers actually answer the objective's facet; a pile of loosely-related papers is still a gap.

VENUE RULE: if the objective targets a specific journal or conference (e.g. "Expert Systems with Applications", "NeurIPS"), set the replan task's "venue" field to that exact name and keep the query CLEAN — the backend routes venue-filtered tasks through Google Scholar's source: operator. NEVER put the venue name inside the "query" string (a quoted journal name there just does a plain keyword search and misses the venue filter). If the objective names no venue, leave "venue": null.

Bias strongly toward "final". Extra searches cost time; replan only when a facet is unmistakably thin.

Output ONLY a JSON object (no prose, no code fences), exactly one of:
{"decision": "final"}
{"decision": "replan", "search_plan": [{"id": "r1", "query": "...", "source": "external", "venue": null, "min_year": null, "max_year": null, "min_citations": null, "sort": "relevance", "depends_on": []}]}"""


async def join_or_replan(
    objective: str,
    shortlist: list[dict],
    facet_summary: list[str],
    model: str | None = None,
) -> dict:
    """Tier-2 LLM joiner: judge coverage from a per-facet strong-paper report plus
    the FULL, untrimmed abstracts of a small cosine-ranked shortlist. Returns
    ``{"decision": "final"}`` or ``{"decision": "replan", "search_plan": [...]}``.

    Called only for the ambiguous middle — the compiler's cheap Tier-1 numeric gate
    (every facet ≥ K strong papers) already finalizes the clear cases without an LLM.
    Abstracts are NEVER trimmed; context is bounded by shortlisting FEW papers, not by
    cutting abstract text. Best-effort: any failure resolves to ``final``.
    """
    if not shortlist and not facet_summary:
        return {"decision": "final"}

    model = model or settings.research_planner_model or "deepseek/deepseek-v4-flash-0731"

    lines = [f"Objective: {objective}", "", "Per-subtopic coverage (strong = highly relevant):"]
    lines += [f"- {s}" for s in facet_summary]
    lines += ["", "Most relevant papers found so far (FULL abstracts):"]
    for p in shortlist:
        lines.append(
            f'[{p.get("n")}] {p.get("title","")} '
            f'({p.get("venue") or "?"}, {p.get("year") or "?"}, {p.get("citations", 0)} cit)'
        )
        lines.append(f'  Abstract: {p.get("abstract") or ""}')  # full — never trimmed
    user_content = "\n".join(lines)

    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    create_kwargs: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": _JOINER_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "max_tokens": 1200,
        "temperature": 0.1,
    }
    extras = openrouter_extra_body(model, reasoning=False)
    if extras:
        create_kwargs["extra_body"] = extras

    try:
        resp = await client.chat.completions.create(**create_kwargs)
    except Exception as e:
        logger.warning("[research-joiner] API call failed; finalizing: %s", e)
        return {"decision": "final"}

    await _bill_planner(resp, model)

    try:
        content = resp.choices[0].message.content
    except Exception:
        content = None
    parsed = _parse_json(content) or {}
    if str(parsed.get("decision") or "").strip().lower() == "replan":
        plan = _coerce_search_plan(parsed.get("search_plan"), max_tasks=3)
        if plan:
            return {"decision": "replan", "search_plan": plan}
    return {"decision": "final"}


async def select_relevant_papers(
    query: str,
    papers: list[dict],
    model: str | None = None,
) -> list[int] | None:
    """LLM title filter for answering FROM the collection. Shows the model every
    paper's TITLE (+ authors/venue/year — no abstracts, so it's cheap over hundreds)
    and asks which are actually needed to answer the query. Returns the DYNAMIC set
    of 1-based positions to keep — one if one is relevant, empty if none — so we
    never send a fixed 25 when the query needs 1. Returns ``None`` on failure so the
    caller can fall back (an empty list `[]` is a deliberate "nothing relevant").

    Papers are addressed by POSITION (1..N), not citation number, so the caller can
    assign contiguous [n]s to only the kept papers afterward."""
    if not papers:
        return []
    model = model or settings.research_planner_model or "deepseek/deepseek-v4-flash-0731"

    lines = [
        f"Query: {query}", "",
        "Indexed papers below (numbered). Return ONLY the numbers whose CONTENT is "
        "needed to answer the query. Be strict: if just one is relevant, return one; "
        "if none are, return an empty list. Do NOT include a paper for keyword "
        "overlap alone or because it is highly cited.", "",
    ]
    for i, p in enumerate(papers, 1):
        lines.append(
            f'{i}. {p.get("title","")} — {p.get("authors") or "?"}, '
            f'{p.get("venue") or "?"} {p.get("year") or "?"}'
        )
    lines.append('\nOutput ONLY JSON: {"keep": [<numbers>]}')
    user_content = "\n".join(lines)

    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    create_kwargs: dict = {
        "model": model,
        "messages": [{"role": "user", "content": user_content}],
        "max_tokens": 600,
        "temperature": 0.1,
    }
    extras = openrouter_extra_body(model, reasoning=False)
    if extras:
        create_kwargs["extra_body"] = extras

    try:
        resp = await client.chat.completions.create(**create_kwargs)
    except Exception as e:
        logger.warning("[research-answer] title filter failed: %s", e)
        return None
    await _bill_planner(resp, model)

    try:
        content = resp.choices[0].message.content
    except Exception:
        content = None
    parsed = _parse_json(content)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("keep"), list):
        return None
    n = len(papers)
    kept: list[int] = []
    for x in parsed["keep"]:
        try:
            xi = int(x)
        except (TypeError, ValueError):
            continue
        if 1 <= xi <= n and xi not in kept:
            kept.append(xi)
    return kept


async def refine_selection(
    objective: str,
    candidates: list[dict],
    cos_by_n: dict[int, float],
    model: str | None = None,
) -> list[int]:
    """Stage-2 LLM refine: over paper METADATA ONLY (title/venue/year/citations +
    the objective-relevance score — NO abstracts, so it stays cheap), return the
    subset of citation numbers actually needed to answer the objective, dropping
    off-topic papers and near-duplicates cosine can't see. Dynamic size.

    Only invoked by the compiler's auto-gate (crowded threshold band / binding clamp
    / intra-set redundancy). Best-effort: on any failure, keep ALL candidates so a
    refine hiccup never silently drops papers. Bills under the planner source."""
    if not candidates:
        return []
    model = model or settings.research_planner_model or "deepseek/deepseek-v4-flash-0731"
    keep_all = [p.get("n") for p in candidates if p.get("n") is not None]

    lines = [
        f"Objective: {objective}", "",
        "Candidate papers already found (metadata only). Return the SUBSET actually "
        "needed to answer the objective — drop off-topic papers and near-duplicates. "
        "Keep as many or as few as are genuinely useful; do not pad.", "",
    ]
    for p in candidates:
        n = p.get("n")
        lines.append(
            f'[{n}] {p.get("title","")} — {p.get("venue") or "?"}, '
            f'{p.get("year") or "?"}, {p.get("citations", 0)} cit (rel={cos_by_n.get(n, 0.0):.2f})'
        )
    lines.append('\nOutput ONLY JSON: {"keep": [<citation numbers to keep>]}')
    user_content = "\n".join(lines)

    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    create_kwargs: dict = {
        "model": model,
        "messages": [{"role": "user", "content": user_content}],
        "max_tokens": 400,
        "temperature": 0.1,
    }
    extras = openrouter_extra_body(model, reasoning=False)
    if extras:
        create_kwargs["extra_body"] = extras

    try:
        resp = await client.chat.completions.create(**create_kwargs)
    except Exception as e:
        logger.warning("[research-select] refine API failed; keeping all: %s", e)
        return keep_all
    await _bill_planner(resp, model)

    try:
        content = resp.choices[0].message.content
    except Exception:
        content = None
    parsed = _parse_json(content) or {}
    raw = parsed.get("keep")
    if not isinstance(raw, list):
        return keep_all
    valid = set(keep_all)
    kept = []
    for x in raw:
        try:
            xi = int(x)
        except (TypeError, ValueError):
            continue
        if xi in valid and xi not in kept:
            kept.append(xi)
    return kept or keep_all
