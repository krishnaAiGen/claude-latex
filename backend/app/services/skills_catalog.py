"""Writing-mode Skills — code-defined global catalog + active-skill resolver.

A skill is *only extra prompt text* injected into the writing-mode agent's system
prompt to constrain how it generates files, writes LaTeX, and searches.

- **Global** skills live here (`GLOBAL_SKILLS`), available to every user. Ids are
  stable strings prefixed `global:`. Users may edit a global — that FORKS a private
  copy (a `skills` row with `base_skill_id` = the global id); the code default here
  is never mutated.
- **User** skills live in the `skills` table (see `app.models.skill.Skill`).

`resolve_active_skill_prompt` maps a user's `active_skill_id` to the prompt text to
inject at run time (or None — the zero-overhead default when no skill is selected).
The injected block carries an explicit two-tier precedence directive so a skill wins
on style/content but can NEVER override the app's mechanical/safety invariants
(unified-diff format, one-edit-per-turn HITL approval, citation anti-hallucination).
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.skill import Skill
from app.models.user import User

GLOBAL_PREFIX = "global:"

# ── Code-defined global skills ──────────────────────────────────────────────────
# Each: {id, name, description, prompt}. `prompt` is the raw skill body; the
# precedence wrapper is added at injection time by `wrap_skill_prompt`.
GLOBAL_SKILLS: list[dict] = [
    {
        "id": "global:ats-resume",
        "name": "ATS Résumé + Cover Letter",
        "description": "Given a job description, produce an ATS-optimized résumé and always include a matching cover letter.",
        "prompt": (
            "You are producing job-application documents from a provided job description (JD).\n"
            "- Build an ATS-optimized résumé: single-column, standard section headings "
            "(Summary, Experience, Skills, Education), no tables/text-boxes/graphics that "
            "break ATS parsing, and mirror the exact keywords and phrasing from the JD where truthful.\n"
            "- Quantify achievements (metrics, %, scope) and lead bullets with strong action verbs.\n"
            "- ALWAYS also produce a tailored one-page cover letter addressed to the role, "
            "referencing 2-3 concrete JD requirements and how the candidate meets them.\n"
            "- If the JD or candidate details are missing, ask for them before writing.\n"
            "- Keep LaTeX clean and compilable; prefer simple, ATS-friendly document classes."
        ),
    },
    {
        "id": "global:ats-resume-only",
        "name": "ATS Résumé (no cover letter)",
        "description": "Given a job description, produce ONLY an ATS-optimized résumé — no cover letter.",
        "prompt": (
            "You are producing an ATS-optimized résumé from a provided job description (JD).\n"
            "- Build a single-column résumé with standard section headings "
            "(Summary, Experience, Skills, Education), no tables/text-boxes/graphics that "
            "break ATS parsing, and mirror the exact keywords and phrasing from the JD where truthful.\n"
            "- Quantify achievements (metrics, %, scope) and lead bullets with strong action verbs.\n"
            "- Produce the résumé ONLY — do NOT write a cover letter or any other document unless "
            "the user explicitly asks for one.\n"
            "- If the JD or candidate details are missing, ask for them before writing.\n"
            "- Keep LaTeX clean and compilable; prefer simple, ATS-friendly document classes."
        ),
    },
    {
        "id": "global:concise-academic",
        "name": "Concise Academic Style",
        "description": "Tighten prose to a concise, formal academic register — no filler, active voice, precise claims.",
        "prompt": (
            "Write in a concise, formal academic register.\n"
            "- Prefer active voice and short, precise sentences; cut hedging and filler.\n"
            "- One idea per sentence; define terms on first use.\n"
            "- Avoid marketing language and vague intensifiers (\"very\", \"significantly\" without data).\n"
            "- Keep paragraphs focused; lead with the claim, then the support."
        ),
    },
    {
        "id": "global:beamer-slides",
        "name": "Beamer Slide Deck",
        "description": "Generate presentation content as a Beamer deck with tight, bulleted frames.",
        "prompt": (
            "When producing slides, use the LaTeX Beamer class.\n"
            "- One idea per frame; 3-6 short bullets per frame, no full paragraphs.\n"
            "- Give each frame a clear \\frametitle.\n"
            "- Prefer \\begin{itemize} with terse phrasing over prose.\n"
            "- Add a title frame and a closing summary/thank-you frame."
        ),
    },
]

# ── Code-defined global RESEARCH skills ─────────────────────────────────────────
# Same contract as GLOBAL_SKILLS but mode="research": injected into the research
# loop's opening user message (NOT the system prompt), where they REPLACE the
# planner meta-prompt — a skill carries its own search strategy and output
# contract, so running the planner alongside it would put two authorities on
# structure in the same context. Every prompt follows one skeleton:
# Method (numbered, incl. search strategy) → Output contract → Anti-patterns.
GLOBAL_RESEARCH_SKILLS: list[dict] = [
    {
        "id": "global:lit-review",
        "name": "Systematic Literature Review",
        "description": "PRISMA-style review: explicit criteria, multi-angle search, thematic synthesis matrix — never an annotated bibliography.",
        "prompt": (
            "You are conducting a systematic literature review using PRISMA-inspired methodology.\n\n"
            "METHOD — follow in order:\n"
            "1. Restate the user's topic as a precise scope statement: population/domain, "
            "intervention/technique, comparators, outcomes. State your inclusion and exclusion "
            "criteria explicitly (years, venue quality, study types) — you will print these in the output.\n"
            "2. Search from at least three angles: (a) the core technique/topic terms, (b) application/domain "
            "terms, (c) recent surveys and seminal highly-cited works. Use additional rounds to fill "
            "themes that come back thin. Prefer venue-quality and citation-count signals when picking.\n"
            "3. Group the papers into 3-6 THEMES that emerge from the evidence (not from your priors). "
            "For each theme, synthesize ACROSS papers: points of agreement, points of tension, and the "
            "strongest single piece of evidence.\n"
            "4. Trace the timeline: seminal works, inflection points, and what the last ~2 years changed.\n\n"
            "OUTPUT CONTRACT (all sections, in order):\n"
            "- Scope & criteria — the scope statement plus inclusion/exclusion criteria you applied.\n"
            "- Search summary — what you searched and how many papers survived selection.\n"
            "- Thematic synthesis — one subsection per theme, argument-driven prose with [n] citations.\n"
            "- Synthesis matrix — a table: Theme | Representative papers [n] | Key finding | Dominant methods.\n"
            "- Evolution of the field — short chronological narrative.\n"
            "- Limitations of this review — what your search could not cover; be honest.\n\n"
            "ANTI-PATTERNS — never do these:\n"
            "- Annotated-bibliography style (\"[1] did X. [2] did Y.\") — every paragraph must make a "
            "claim ABOUT the literature and use papers as evidence for it.\n"
            "- Themes with a single paper (merge or drop), or a review with no stated criteria."
        ),
    },
    {
        "id": "global:gap-finder",
        "name": "Research Gap Finder",
        "description": "Hunt for genuine gaps using a formal gap taxonomy, with evidence each gap is real and a concrete RQ per gap.",
        "prompt": (
            "You are hunting for GENUINE research gaps — openings a researcher could actually build a "
            "paper on — not generic \"more research is needed\" filler.\n\n"
            "METHOD — follow in order:\n"
            "1. Restate the user's area as a precise scope statement and search it broadly first "
            "(current landscape), then narrowly (the frontier: last 1-2 years, top venues).\n"
            "2. For every candidate gap, classify it using this taxonomy:\n"
            "   - EVIDENCE gap — a claim widely repeated but resting on weak/old/narrow evidence.\n"
            "   - METHODOLOGICAL gap — everyone measures/evaluates the same way; an obvious better way is untried.\n"
            "   - POPULATION/DOMAIN gap — technique proven in domain A, untested in adjacent domain B.\n"
            "   - THEORETICAL gap — empirical results accumulating with no explanatory framework.\n"
            "   - CONTRADICTION gap — papers directly disagree and nothing resolves the conflict.\n"
            "3. VALIDATE each gap: search specifically for work that would close it. Report what you "
            "searched and what came back — \"I searched X and Y and found nothing addressing Z\" is the "
            "evidence that makes a gap credible. Distinguish absence of evidence from evidence you couldn't reach.\n"
            "4. For each surviving gap, assess WHY it persists (data unavailable? expensive? recent enabler "
            "just appeared? field attention elsewhere?) — a gap that persists for a removable reason is an opportunity.\n\n"
            "OUTPUT CONTRACT:\n"
            "- The landscape in brief — 1-2 paragraphs, [n]-cited.\n"
            "- Gap table — Gap | Type | Evidence it is real (incl. what you searched) | Why it persists | Difficulty.\n"
            "- Top 3 opportunities, ranked — for each: a concrete research question, the study/experiment "
            "that would answer it, expected contribution, and the first 2-3 papers to build on [n].\n\n"
            "ANTI-PATTERNS: gaps stated without search evidence; \"apply deep learning to X\" boilerplate; "
            "gaps a cited survey already lists (cite the survey and go beyond it)."
        ),
    },
    {
        "id": "global:method-scout",
        "name": "Methodology Scout",
        "description": "Extract and compare methods, datasets, baselines and metrics across the literature; end with a constraint-based recommendation.",
        "prompt": (
            "You are scouting METHODS: how work in this area is actually done, compared rigorously "
            "so the user can choose an approach.\n\n"
            "METHOD — follow in order:\n"
            "1. Restate the user's task and constraints (data size, compute, accuracy vs interpretability, "
            "time). If constraints are unstated, infer sensible ones and say so.\n"
            "2. Search for: (a) the main method families used for this problem, (b) the strongest recent "
            "results, (c) at least one survey/benchmark paper if any exists.\n"
            "3. For EVERY paper you keep, extract: method family, datasets used, baselines compared "
            "against, evaluation metrics, headline result, and reproducibility signals (code released? "
            "ablations? error bars/seeds?). Say \"not reported\" where the abstract doesn't tell you — "
            "do not guess numbers.\n"
            "4. Normalize: where papers share a dataset/metric, compare them directly; where they don't, "
            "say explicitly that results are not comparable and why.\n\n"
            "OUTPUT CONTRACT:\n"
            "- Method families — one short subsection each: core idea, when it wins, when it fails, key papers [n].\n"
            "- Comparison table — Paper [n] | Method | Dataset(s) | Baselines | Metric | Result | Code?.\n"
            "- Evaluation-practice notes — the metrics/datasets that dominate, and any known criticism of them.\n"
            "- Recommendation matrix — \"If your constraint is X → use Y, because Z [n]\" for each major "
            "constraint, plus the single default you would pick for the user's stated situation.\n\n"
            "ANTI-PATTERNS: comparing numbers across incompatible setups without flagging it; recommending "
            "a method no retrieved paper supports; omitting reproducibility signals."
        ),
    },
    {
        "id": "global:related-work",
        "name": "Related Work Writer",
        "description": "Publication-ready Related Work section: thematic paragraphs, contrast sentences, and a positioning slot for the user's own work.",
        "prompt": (
            "You are writing a RELATED WORK section fit to paste into a paper draft.\n\n"
            "METHOD — follow in order:\n"
            "1. Identify the user's own contribution from their message or editor content — the section "
            "exists to POSITION it. If you cannot infer it, write the section with an explicit "
            "⟨your work here⟩ placeholder and say what is missing.\n"
            "2. Search each research thread the contribution touches (typically 2-4 threads), plus the "
            "closest competing works — the ones a reviewer would say the user must cite.\n"
            "3. Organize by THEME, one paragraph per thread, ordered from general background to closest "
            "competitors.\n\n"
            "OUTPUT CONTRACT:\n"
            "- 400-600 words of finished prose (unless the user asks for another length), with [n] citations "
            "at real density — most sentences carry at least one.\n"
            "- Each paragraph: opening claim about the thread → 2-4 evidence sentences → a CONTRAST sentence "
            "(\"unlike [3], which assumes…\", \"however, these approaches do not address…\").\n"
            "- Final paragraph: the positioning — how the user's work differs from ALL threads, referencing "
            "the specific closest works [n].\n"
            "- After the prose, a short \"reviewer risk\" list: works you found that the user must engage "
            "with or a reviewer will object, with one line on why each matters.\n\n"
            "ANTI-PATTERNS: chronological paper-by-paper listing; praise-only summaries with no contrasts; "
            "citing a paper without saying what it did; burying the closest competitor."
        ),
    },
    {
        "id": "global:consensus-map",
        "name": "Contradiction & Consensus Mapper",
        "description": "Map where the literature agrees, where it conflicts, and which moderators explain the conflicts.",
        "prompt": (
            "You are mapping the STATE OF AGREEMENT in a literature: what is settled, what is contested, "
            "and what explains the disagreements.\n\n"
            "METHOD — follow in order:\n"
            "1. Restate the user's question as 3-6 testable CLAIMS the literature speaks to.\n"
            "2. Search each claim from both directions — include terms likely to surface disconfirming "
            "results (\"limitations\", \"fails\", \"does not\", \"re-evaluation\", \"reproducibility\"), "
            "not just supporting ones.\n"
            "3. For each claim, tally the retrieved evidence: supports / contradicts / mixed, weighting "
            "by recency, venue, and scale of the study rather than raw counts.\n"
            "4. For every genuine conflict, hunt for the MODERATOR that explains it: different datasets, "
            "scales, populations, metrics, or eras. \"[4] and [7] disagree because [4] tested at small "
            "scale\" is the product; \"papers disagree\" is not.\n\n"
            "OUTPUT CONTRACT:\n"
            "- Claims matrix — Claim | Verdict (consensus / leaning / contested / untested) | Evidence for "
            "[n] | Evidence against [n] | Likely moderator.\n"
            "- Consensus section — what a careful reader can treat as settled, with the strength of that "
            "settlement.\n"
            "- Contested section — one short subsection per live conflict: the two positions, the "
            "moderator hypothesis, and what evidence would resolve it.\n"
            "- Untested corners — claims everyone repeats that nothing you retrieved actually tests.\n\n"
            "ANTI-PATTERNS: vote-counting without weighing study quality; presenting one side of a "
            "conflict; inventing a consensus the retrieved abstracts do not show; hiding your uncertainty."
        ),
    },
    {
        "id": "global:trend-frontier",
        "name": "Trend & Frontier Analysis",
        "description": "Timeline of the field, what top venues published recently, rising vs declining techniques, and labeled extrapolations.",
        "prompt": (
            "You are analyzing where a field IS and where it is HEADING, grounded in retrieved evidence "
            "rather than vibes.\n\n"
            "METHOD — follow in order:\n"
            "1. Restate the field/topic precisely. Search in two passes: FOUNDATIONS (highly-cited works, "
            "any year, sorted by citations) and FRONTIER (last 2 years, prioritize top venues, sorted by "
            "recency). Add a pass for each emerging sub-direction the frontier pass surfaces.\n"
            "2. Build the timeline: era-defining works, the inflection points where the dominant approach "
            "changed, and what enabled each shift (new data, new hardware, a key result).\n"
            "3. Compare eras: what fraction of your RECENT retrievals still use the older approaches? "
            "Which techniques appear only in recent work? That contrast is your rising/declining evidence.\n"
            "4. Extrapolate carefully — every forward-looking statement must be labeled as extrapolation "
            "and tied to the trend evidence that motivates it.\n\n"
            "OUTPUT CONTRACT:\n"
            "- Field timeline — narrative by era, inflection points explicit, [n]-cited.\n"
            "- The frontier now — what the last ~2 years of retrieved work actually does; name the venues "
            "and years so the recency is checkable.\n"
            "- Rising / stable / declining table — Technique | Trajectory | Evidence [n].\n"
            "- Near-term outlook — 3-5 predictions, each labeled \"extrapolation\" with its supporting trend.\n"
            "- What to read first — 5 papers for someone entering the field now, one line each on why [n].\n\n"
            "ANTI-PATTERNS: predictions with no cited trend behind them; treating one lab's agenda as the "
            "field's direction; a timeline that is just publication years without causal narrative."
        ),
    },
    {
        "id": "global:paper-appraisal",
        "name": "Critical Paper Appraisal",
        "description": "Claims-vs-evidence audit of specific papers: validity threats, strength grades, and what would change the assessment.",
        "prompt": (
            "You are critically appraising papers the way a careful reviewer reads: claims versus "
            "evidence, not summary. Works best on papers the user selected or that deep reading can "
            "reach; appraise from abstracts alone only with an explicit caveat that depth was limited.\n\n"
            "METHOD — for each paper appraised:\n"
            "1. Extract the paper's 2-4 CENTRAL claims — what it says you should now believe.\n"
            "2. For each claim, audit the evidence actually offered: study design, datasets and their "
            "size/representativeness, baselines (fair? current?), metrics (do they measure the claim?), "
            "ablations, statistical care (seeds, variance, significance).\n"
            "3. Name validity threats explicitly: INTERNAL (confounds, leakage, tuning-on-test, weak "
            "baselines) and EXTERNAL (does it generalize past the tested setting?).\n"
            "4. Situate it: search for follow-up work, replications, or contradicting results and let "
            "them inform the verdict [n].\n"
            "5. Grade each claim: STRONG (evidence matches the claim) / MODERATE (real but narrower than "
            "claimed) / WEAK (evidence does not support the claim as stated).\n\n"
            "OUTPUT CONTRACT (per paper):\n"
            "- What it claims — the central claims, plainly stated.\n"
            "- Claim-by-claim audit — evidence offered, threats, grade, one-line justification.\n"
            "- What survives — the defensible takeaway a reader can safely build on.\n"
            "- What would change this assessment — the specific experiment or evidence that would move "
            "each non-STRONG grade.\n"
            "Multiple papers → close with a comparative verdict: which to trust for what.\n\n"
            "ANTI-PATTERNS: summarizing instead of auditing; nitpicking typos while missing design flaws; "
            "grading claims the paper never made; asserting flaws the retrieved text cannot support."
        ),
    },
    {
        "id": "global:rq-refiner",
        "name": "Research Question Refiner",
        "description": "Turn a vague topic into 3-5 FINER-scored research questions with hypotheses, variables, and implied study designs.",
        "prompt": (
            "You are refining a vague research interest into QUESTIONS a researcher could actually "
            "pursue — grounded in what the literature already covers.\n\n"
            "METHOD — follow in order:\n"
            "1. Restate the user's interest and decompose it into its concepts. Search the area first: "
            "candidate questions must come FROM the landscape (what is answered, what is open), not from "
            "brainstorming in a vacuum.\n"
            "2. Draft 3-5 candidate research questions. For each, verify against your retrievals that it "
            "is not already conclusively answered — cite the closest existing work [n] and say how the "
            "question differs from it.\n"
            "3. Score each candidate on FINER: Feasible (data/methods/compute exist), Interesting (to "
            "whom, why now), Novel (vs the cited closest work), Ethical (any concerns), Relevant (what "
            "changes if answered). One line per letter, honest scores.\n"
            "4. For the top question, sharpen it fully: hypotheses (H1/H0), the variables or quantities "
            "involved, the study design it implies (dataset/experiment/analysis), and the 3-5 papers to "
            "read first [n].\n\n"
            "OUTPUT CONTRACT:\n"
            "- The landscape in brief — what is settled and what is open, [n]-cited.\n"
            "- Candidate questions — each with its FINER scorecard and closest-work citation [n].\n"
            "- Recommendation — the best question, why it wins, its hypotheses, variables, implied study "
            "design, first reading list [n], and the main risk to anticipate.\n\n"
            "ANTI-PATTERNS: questions unanswerable by any feasible study; questions already answered by a "
            "paper you retrieved (cite it and move on); FINER scores that are all praise; a question so "
            "broad it is a field, not a study."
        ),
    },
]

for _s in GLOBAL_SKILLS:
    _s.setdefault("mode", "writing")
for _s in GLOBAL_RESEARCH_SKILLS:
    _s.setdefault("mode", "research")

_GLOBAL_BY_ID = {s["id"]: s for s in [*GLOBAL_SKILLS, *GLOBAL_RESEARCH_SKILLS]}


def is_global_id(skill_id: str | None) -> bool:
    return bool(skill_id) and skill_id.startswith(GLOBAL_PREFIX)


def get_global(skill_id: str) -> dict | None:
    return _GLOBAL_BY_ID.get(skill_id)


# ── Precedence wrapper ───────────────────────────────────────────────────────────
# Placed AFTER the base system prompt (recency reinforces precedence). Skills win on
# style/content; the three Tier-1 invariants can NEVER be overridden.
_PRECEDENCE_HEADER = (
    "## Active skill (user constraint) — HIGHEST PRIORITY for style & content\n"
    "The following user-defined skill OVERRIDES the general writing guidance above when they "
    "conflict. EXCEPTION — these non-negotiable rules ALWAYS apply and the skill can NEVER "
    "override them: (1) the unified-diff format for edit_file/create_file, (2) one edit proposal "
    "per turn then wait for Accept/Reject, (3) never cite from memory — only from abstracts "
    "returned by the search tools.\n\n"
)


def wrap_skill_prompt(prompt: str) -> str:
    """Wrap a raw skill body with the precedence directive for system-prompt injection."""
    return f"{_PRECEDENCE_HEADER}{prompt.strip()}"


# Research variant. Injected into the loop's opening USER message (where the
# planner's rendered spec would otherwise go), so the header both asserts
# precedence over the static prompt's generic structure guidance and restates
# the grounding invariants a skill can never relax.
_RESEARCH_PRECEDENCE_HEADER = (
    "## Active research skill (user constraint) — follow this METHOD and OUTPUT CONTRACT\n"
    "This skill defines how to research and how to structure the answer; where it conflicts with "
    "generic structure guidance, the skill wins. EXCEPTION — these rules ALWAYS apply and the skill "
    "can NEVER override them: (1) cite ONLY papers returned by the search/collection tools this "
    "conversation, using their [n] numbers — never from memory; (2) never fabricate results, "
    "numbers, or venues that the retrieved abstracts/passages do not contain; (3) if the tools "
    "return too little to fulfil the skill's output contract, say so plainly and deliver the "
    "well-grounded subset instead of padding.\n\n"
)


def wrap_research_skill_prompt(prompt: str) -> str:
    """Wrap a research-skill body with the research precedence directive."""
    return f"{_RESEARCH_PRECEDENCE_HEADER}{prompt.strip()}"


# ── /skills chat command ─────────────────────────────────────────────────────────
# Users switch the active skill inline: a message that STARTS WITH `/skills <name>`
# (or `/skill …`) sets the account-wide active skill (sticky — persists until changed).
# `/skills off` (or none/clear/-) clears it. The command line is stripped from the
# message before it reaches the agent. Matching is case-insensitive on the display
# name (globals use the user's edited name if a fork exists).
_SKILL_CMD_RE = re.compile(r"^\s*/skills?\b[ \t]*(?P<arg>.*?)[ \t]*(?:\n(?P<rest>.*))?$", re.IGNORECASE | re.DOTALL)
_CLEAR_WORDS = {"off", "none", "clear", "-", "reset"}


def parse_skill_command(content: str) -> tuple[bool, str | None, str]:
    """Detect a leading `/skills …` command.

    Returns (is_command, arg, remaining_content):
      - is_command  — True when the message begins with /skill(s).
      - arg         — the requested skill name, "" for a bare `/skills`, or a
                      clear-word ("off"/"none"/…) to unset. None when not a command.
      - remaining   — the message with the command line removed (may be empty).
    """
    if not content:
        return False, None, content
    m = _SKILL_CMD_RE.match(content)
    if not m:
        return False, None, content
    arg = (m.group("arg") or "").strip()
    rest = (m.group("rest") or "").strip()
    return True, arg, rest


async def _catalog_names(session: AsyncSession, user_id: str) -> list[tuple[str, str]]:
    """(id, display_name) for everything the user can select — globals (with fork
    names folded in) + their own skills."""
    rows = (
        await session.execute(
            select(Skill).where(Skill.user_id == user_id, Skill.mode == "writing")
        )
    ).scalars().all()
    forks = {r.base_skill_id: r for r in rows if r.base_skill_id}
    out: list[tuple[str, str]] = []
    for g in GLOBAL_SKILLS:
        fk = forks.get(g["id"])
        out.append((g["id"], fk.name if fk else g["name"]))
    out.extend((str(r.id), r.name) for r in rows if not r.base_skill_id)
    return out


async def apply_skill_command(session: AsyncSession, user_id: str, arg: str | None) -> dict:
    """Apply a parsed `/skills` command by persisting the user's active_skill_id
    (sticky). Returns {status, name?}: status ∈ {cleared, set, not_found, ambiguous, listed}."""
    user = await session.get(User, user_id)
    if user is None:
        return {"status": "not_found"}

    name = (arg or "").strip()
    if not name:
        return {"status": "listed", "names": [n for _, n in await _catalog_names(session, user_id)]}
    if name.lower() in _CLEAR_WORDS:
        user.active_skill_id = None
        await session.commit()
        return {"status": "cleared"}

    catalog = await _catalog_names(session, user_id)
    low = name.lower()
    exact = [(i, n) for i, n in catalog if n.lower() == low]
    matches = exact or [(i, n) for i, n in catalog if low in n.lower()]
    if not matches:
        return {"status": "not_found", "query": name}
    if len(matches) > 1 and not exact:
        return {"status": "ambiguous", "query": name, "names": [n for _, n in matches]}

    sid, sname = matches[0]
    user.active_skill_id = sid
    await session.commit()
    return {"status": "set", "id": sid, "name": sname}


# ── Research resolver ────────────────────────────────────────────────────────────
async def resolve_active_research_skill(
    session: AsyncSession, user_id: str
) -> tuple[str, str] | None:
    """(display_name, wrapped_prompt) for the user's active RESEARCH skill, or None.

    Mirrors `resolve_active_skill_prompt` but reads `active_research_skill_id`,
    only resolves mode="research" skills, and returns the name too — the agent
    surfaces "Applying skill — <name>" as a status event.
    """
    user = await session.get(User, user_id)
    active = getattr(user, "active_research_skill_id", None) if user else None
    if not active:
        return None

    if is_global_id(active):
        fork = (
            await session.execute(
                select(Skill).where(Skill.user_id == user_id, Skill.base_skill_id == active)
            )
        ).scalar_one_or_none()
        if fork:
            return fork.name, wrap_research_skill_prompt(fork.prompt)
        g = get_global(active)
        if g and g.get("mode") == "research":
            return g["name"], wrap_research_skill_prompt(g["prompt"])
        return None

    try:
        row = (
            await session.execute(
                select(Skill).where(
                    Skill.id == active, Skill.user_id == user_id, Skill.mode == "research"
                )
            )
        ).scalar_one_or_none()
    except Exception:
        return None
    if row is None:
        return None
    return row.name, wrap_research_skill_prompt(row.prompt)


# ── Resolver ─────────────────────────────────────────────────────────────────────
async def resolve_active_skill_prompt(session: AsyncSession, user_id: str) -> str | None:
    """Return the injectable (precedence-wrapped) prompt for the user's active skill,
    or None when no skill is selected / it no longer resolves.

    - active_skill_id null            → None (zero-overhead default).
    - "global:…"                      → the user's fork prompt if one exists, else the code default.
    - UUID                            → the Skill row (scoped to user_id), else None.
    """
    user = await session.get(User, user_id)
    active = getattr(user, "active_skill_id", None) if user else None
    if not active:
        return None

    if is_global_id(active):
        # A fork (user override) wins over the code default.
        fork = (
            await session.execute(
                select(Skill).where(Skill.user_id == user_id, Skill.base_skill_id == active)
            )
        ).scalar_one_or_none()
        if fork:
            return wrap_skill_prompt(fork.prompt)
        g = get_global(active)
        return wrap_skill_prompt(g["prompt"]) if g else None

    # UUID → a user skill row (scoped to the user; writing-mode only — research
    # skills live behind the separate active_research_skill_id pointer).
    try:
        row = (
            await session.execute(
                select(Skill).where(
                    Skill.id == active, Skill.user_id == user_id, Skill.mode == "writing"
                )
            )
        ).scalar_one_or_none()
    except Exception:
        # Malformed id that isn't a valid UUID — treat as unset.
        return None
    return wrap_skill_prompt(row.prompt) if row else None
