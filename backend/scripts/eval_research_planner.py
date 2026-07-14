"""Inspect + sanity-check the research planner (dynamic response spec).

Runs the planner meta-prompt M over a set of representative queries (including
deliberately vague ones) and prints the generated spec for each, plus basic
structural validations. This is the fast feedback loop for "what kind of dynamic
prompt does it generate?" — the same thing the temporary debug log shows, but
over a fixed battery you can eyeball at once.

Run:
    cd backend && python -m scripts.eval_research_planner

Requires OPENROUTER_API_KEY in the environment / .env. Forces the planner on for
the duration of the run regardless of settings.research_planner_enabled.

Full ON-vs-OFF *review-quality* A/B (LLM judge over a written review) needs the
whole research pipeline (gathered papers, synthesis). Do that manually: toggle
settings.research_planner_enabled, run the same query in research mode twice, and
compare the written reviews for structure/grouping/coverage with citations intact.
"""
import asyncio
import json

from app.config import settings
from app.agent.nodes import research_planner
from app.agent.nodes.research_planner import (
    generate_response_spec,
    render_spec_for_synthesis,
    render_objective_for_loop,
    _ALLOWED_FORMATS,
    _ALLOWED_GROUPING,
    _ALLOWED_DEPTH,
    _ALLOWED_DOMAIN_FAMILY,
    _ALLOWED_TASK_TYPE,
    _ALLOWED_APPRAISAL,
)

QUERIES = [
    # Deliberately vague — the planner's main value is refining these:
    "literature review on data poisoning in federated learning",
    "federated learning",
    "tell me about backdoor attacks",
    # Specific CS — refined_objective should stay close to the original:
    "compare differential privacy defenses against gradient leakage in FL, 2022-2025, with a table of privacy budget vs accuracy",
    "a chronological survey of vision transformers",
    "what are the main evaluation benchmarks for code LLMs",
    # Cross-domain — should NOT get a CS frame; check domain_family / appraisal / grouping:
    "does intermittent fasting improve glycemic control in type 2 diabetes",  # life_biomedical -> systematic_review / pico_grade
    "how have scholars interpreted the ending of Toni Morrison's Beloved",  # humanities -> debate_mapping / source_criticism
    "what's missing in the literature on teacher burnout interventions",  # social_behavioral -> gap_analysis / construct_validity
    "review of measurements of the Hubble constant and the tension between them",  # physical_sciences -> measurement_uncertainty
    "survey of approaches to the P vs NP problem",  # formal_math -> proof_rigor
]


def _validate(spec: dict) -> list[str]:
    """Return a list of problems (empty = clean)."""
    problems = []
    if not spec.get("refined_objective"):
        problems.append("empty refined_objective")
    if spec.get("domain_family") not in _ALLOWED_DOMAIN_FAMILY:
        problems.append(f"bad domain_family={spec.get('domain_family')}")
    if spec.get("task_type") not in _ALLOWED_TASK_TYPE:
        problems.append(f"bad task_type={spec.get('task_type')}")
    if spec.get("response_format") not in _ALLOWED_FORMATS:
        problems.append(f"bad response_format={spec.get('response_format')}")
    if spec.get("grouping_strategy") not in _ALLOWED_GROUPING:
        problems.append(f"bad grouping_strategy={spec.get('grouping_strategy')}")
    if spec.get("depth") not in _ALLOWED_DEPTH:
        problems.append(f"bad depth={spec.get('depth')}")
    if spec.get("appraisal_framework") not in _ALLOWED_APPRAISAL:
        problems.append(f"bad appraisal_framework={spec.get('appraisal_framework')}")
    lenses = spec.get("analytical_lenses") or []
    if not (2 <= len(lenses) <= 5):
        problems.append(f"analytical_lenses count={len(lenses)} (want 2-5)")
    if any(not isinstance(l, dict) or not l.get("directive") for l in lenses):
        problems.append("lens missing directive")
    if len(spec.get("outline") or []) > 8:
        problems.append("outline > 8")
    if spec.get("include_table") and not spec.get("table_columns"):
        problems.append("include_table true but no table_columns")
    return problems


async def main() -> None:
    settings.research_planner_enabled = True  # force on for the eval run
    print(f"planner model: {settings.research_planner_model}\n" + "=" * 72)

    clean = 0
    for q in QUERIES:
        print(f"\nQ: {q}")
        spec = await generate_response_spec(q)
        if not spec:
            print("  -> spec=None (planner returned nothing — would fall back to static)")
            continue
        problems = _validate(spec)
        clean += not problems
        print("  spec:", json.dumps(spec, indent=2))
        print("  validation:", "OK" if not problems else f"PROBLEMS: {problems}")
        print("  --- synthesis block ---")
        print("  " + render_spec_for_synthesis(spec).replace("\n", "\n  "))
        print("  --- loop block ---")
        print("  " + render_objective_for_loop(spec).replace("\n", "\n  "))

    print("\n" + "=" * 72)
    print(f"{clean}/{len(QUERIES)} specs passed structural validation")


if __name__ == "__main__":
    asyncio.run(main())
