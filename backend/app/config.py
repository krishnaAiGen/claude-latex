import os

from pydantic_settings import BaseSettings
from pydantic import field_validator, model_validator
from pathlib import Path


# Default sentinel values that must never reach production. The validators below
# refuse to start the process if any of these slip through (env not loaded,
# typo in the var name, etc.).
_JWT_DEFAULT = "change-me-in-production"
_ADMIN_PASSWORD_DEFAULT = "admin123"
_JWT_MIN_BYTES = 32
_ADMIN_PASSWORD_MIN_LEN = 12


class Settings(BaseSettings):
    # ── Local edition ────────────────────────────────────────────────────────
    # True when the whole app runs on the user's own computer (see local/): one
    # user, no accounts or billing, files on disk, and the user's own model
    # provider. Off everywhere we host.
    local_mode: bool = False
    # Which provider the user picked: "", "openrouter" or "ollama". Filled from
    # their saved settings (app/routers/local.py), not from the environment.
    local_provider: str = ""
    # Where project files go in the local edition, in place of S3.
    local_files_dir: Path = Path("/data/files")

    # LLM — OpenRouter
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # Model tiers — light (router/keywords) < medium (review, chat) < heavy (LaTeX edits, research_agent fallback)
    heavy_model: str = "anthropic/claude-sonnet-5"       # Chat agent default — Sonnet 5. Editor mode now uses `editor_model` (cheap-first) with Sonnet 5 as the apply-failure fallback; tolerant udiff matcher absorbs the whitespace drift that broke the prior Gemini 3.5 Flash attempt.
    medium_model: str = "deepseek/deepseek-v4-flash-0731"         # Review specialists, chat answer — was DeepSeek V3.2
    synth_model: str = "moonshotai/kimi-k2.6"              # Cheap long-form synthesis (Q&A route once router lands)
    research_tool_model: str = "google/gemini-3-flash-preview"  # research_agent ReAct loop default — Gemini Flash for speed (V4 Pro / Sonnet remain one-click swaps in UI)
    vision_model: str = "google/gemini-3-flash-preview"     # Vision-capable override when an image is attached — the cheap editor models (deepseek-v4-flash-0731) reject image input; Gemini Flash supports both image input and tool-calling for the ReAct loop.

    # Editor mode — udiff format with 4-tier tolerant matcher. Primary model
    # emits unified diffs; on any hunk-apply failure, the partially-applied doc
    # plus the failed hunks are sent to editor_fallback_model for regeneration
    # against the current state (Strategy 2 per-hunk fallback).
    editor_model: str = "deepseek/deepseek-v4-flash-0731"        # cheap-first editing; falls back to editor_fallback_model (Sonnet) on hunk apply failure
    editor_fallback_model: str = "anthropic/claude-sonnet-5"  # Sonnet retry when the udiff cascade refuses one or more hunks

    # Unified editor agent — single Claude-Code-style ReAct loop where every
    # capability (paper search, edit_file, create_file) is a tool, and each
    # mutating tool SUSPENDS via LangGraph interrupt() for inline Accept/Reject
    # before the loop continues. Off by default during rollout; when False the
    # legacy modify_latex / tool_agent / file_editor_agent routing is used.
    unified_agent: bool = False

    # Mark the static system prefix with an Anthropic `cache_control` breakpoint so
    # the provider caches `tools + system` across the many LLM calls a ReAct turn
    # makes (and across interrupt-resume replays). No-op for non-Anthropic models,
    # which do their own implicit caching. Set false to send the prior request shape.
    prompt_caching: bool = True

    # Hybrid transport rollout — when True, writing-mode AI chat runs over HTTP+SSE
    # with the agent run decoupled from the connection (see app/routers/chat_stream.py),
    # and the WebSocket carries only collaboration/presence. When False, chat stays on
    # the WebSocket (the legacy `chat_message` path in ws.py). Off by default so the WS
    # path remains the rollback until SSE is verified. Set CHAT_SSE=true in .env to enable.
    chat_sse: bool = False

    # ── Code mode ────────────────────────────────────────────────────────────
    # Off by default: code mode needs an orchestrator host with Docker access,
    # which not every environment has. With this false the /api/code routes
    # return 404 and nothing else in the app changes.
    code_mode: bool = False
    # The sandbox orchestrator (see orchestrator/). Private address only — this
    # service creates containers, so it must never be routable from outside.
    orchestrator_url: str = "http://localhost:8900"
    orchestrator_token: str = ""
    orchestrator_timeout_seconds: int = 180
    # How long a sandbox's LLM-gateway token stays valid. Short, because it
    # lives inside an untrusted container; the orchestrator rewrites the
    # sandbox config with a fresh one on every cold start.
    sandbox_gateway_token_ttl_seconds: int = 21600  # 6h
    # Default model for code-mode agents. The "sagittra/" prefix names the
    # provider the orchestrator injects into the sandbox config; the rest is
    # the OpenRouter slug the gateway forwards.
    code_model: str = "sagittra/deepseek/deepseek-v4-flash-0731"
    # Models a sandbox is allowed to request through the gateway. A sandbox is
    # untrusted, so it does not get to pick an arbitrary (expensive) model.
    # Every entry must exist in usage_tracker.MODEL_PRICING or its calls bill
    # as zero.
    code_allowed_models: list[str] = [
        "z-ai/glm-5.3-flash",
        "xiaomi/mimo-v2.5",
        "anthropic/claude-sonnet-5",
        "deepseek/deepseek-v4-flash-0731",
        "google/gemini-3-flash-preview",
        "moonshotai/kimi-k2.6",
    ]

    # Local storage (temp files for compilation)
    storage_dir: Path = Path("./storage")
    docker_latex_image: str = "texlive/texlive:latest"
    compile_timeout_seconds: int = 90  # latexmk runs multiple passes, needs more time

    # Database
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_database: str = "postgres"
    postgres_user: str = "postgres"
    postgres_password: str = "postgres"

    @property
    def database_url(self) -> str:
        return f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_database}"

    # AWS S3
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""

    # Auth
    google_client_id: str = ""
    jwt_secret: str = _JWT_DEFAULT
    jwt_algorithm: str = "HS256"
    jwt_expire_hours: int = 72
    admin_email: str = "admin@example.com"
    admin_password: str = _ADMIN_PASSWORD_DEFAULT

    @field_validator("jwt_secret")
    @classmethod
    def _validate_jwt_secret(cls, v: str) -> str:
        # Fail-fast on the public default. A silent fallback here means every
        # token in the system can be forged with a known string.
        if not v or v == _JWT_DEFAULT:
            raise ValueError(
                "JWT_SECRET is set to the public default. "
                "Generate one with `openssl rand -base64 48` and set it in .env."
            )
        if len(v.encode("utf-8")) < _JWT_MIN_BYTES:
            raise ValueError(
                f"JWT_SECRET must be at least {_JWT_MIN_BYTES} bytes "
                f"(got {len(v.encode('utf-8'))}). Use `openssl rand -base64 48`."
            )
        return v

    @field_validator("admin_password")
    @classmethod
    def _validate_admin_password(cls, v: str) -> str:
        # Even though auto-admin-create is being removed (audit C5), the field
        # may still be consumed by a bootstrap script. Refuse the public default
        # and trivially short values regardless of caller.
        if v == _ADMIN_PASSWORD_DEFAULT:
            raise ValueError(
                "ADMIN_PASSWORD is set to the public default. "
                "Set a strong value in .env or unset it entirely."
            )
        if v and len(v) < _ADMIN_PASSWORD_MIN_LEN:
            raise ValueError(
                f"ADMIN_PASSWORD must be at least {_ADMIN_PASSWORD_MIN_LEN} characters."
            )
        return v

    # Redis / arq
    redis_url: str = "redis://localhost:6379/0"

    # When True, the review pipeline runs on the arq worker process (restart-safe,
    # isolated from the web event loop) instead of in-process asyncio.create_task.
    # Requires the arq worker to be running (see app/workers/arq_worker.py and the
    # docker-compose `review-worker` service). Default off so reviews keep working
    # in-process (non-blocking after the Phase-A to_thread hardening) until the
    # worker is deployed and this flag is flipped per-environment.
    review_use_queue: bool = False

    # Rate limiting (slowapi, Redis-backed so limits hold across workers/replicas).
    # Values are slowapi limit strings; ";"-separate multiple windows. Tune via env.
    # These guard the unauthenticated auth endpoints that send email / create rows,
    # keyed per-IP — they stop signup-flood / OTP-spray abuse and Resend quota burn.
    rate_limit_signup: str = "5/minute;20/hour"
    rate_limit_verify_otp: str = "10/minute;60/hour"
    # When the app runs behind a TLS-terminating proxy / load balancer (nginx,
    # Cloudflare, ALB) the client IP is in X-Forwarded-For, not request.client.host.
    # Set false only if the app is directly internet-exposed with no proxy.
    trust_proxy_headers: bool = True

    # Review pipeline — model assignments per role
    agent_model: str = "deepseek/deepseek-v4-flash-0731"      # 4 specialist agents (novelty, soundness, rigor, clarity) — V4 Flash (was V4 Pro)
    dedup_model: str = "anthropic/claude-sonnet-5"      # Deduplication of findings across agents (reliable JSON, ~30-45s)
    meta_model: str = "anthropic/claude-sonnet-5"        # Meta-reviewer synthesis + score calibrator
    light_model: str = "deepseek/deepseek-v4-flash-0731"        # Benchmark filtering, keywords, digest (cheap calls) — V4 Flash (was Gemini 3 Flash)
    fallback_model: str = "anthropic/claude-sonnet-5"    # Retry on any model failure

    # Review chatbot — model assignments
    chat_router_model: str = "deepseek/deepseek-v4-flash-0731"      # Query classifier (general vs review) — V4 Flash (was Gemini 3 Flash)
    chat_answer_model: str = "deepseek/deepseek-v4-flash-0731"      # Chat response generation — V4 Flash (was V4 Pro)
    # Single master switch for verbose file logging across ALL agent pipelines
    # (editor, tool-agent, research, review, review-chat). DEBUG_LOG=true writes
    # detailed per-run logs under backend/logs/* — tool calls, prompts sent,
    # responses received, tokens, and timestamps — for latency/debugging.
    # Leave off in prod to avoid disk fill.
    debug_log: bool = False
    semantic_scholar_api_key: str = ""  # Optional: get free key from semanticscholar.org/product/api
    openalex_api_key: str = ""         # Optional: get free key from openalex.org

    # Research mode — per-session paper cap. Legacy ReAct pause trigger; NO LONGER a
    # user-facing pause (the ReAct loop now bounds itself by iteration steps + a
    # per-search cap, not raw paper count). Kept only for the compiler's unrelated
    # counters and back-compat; the ReAct search tool runs with enforce_budget=False.
    research_paper_budget: int = 50
    # ReAct now paces on REASONING STEPS, not paper count. Each search is capped so a
    # single query can't flood the collection (which prune/relevance-selection would
    # only clean AFTER paying to fetch+embed+delete), and deep mode pauses when it
    # hits its iteration ceiling — reflecting effort, not an arbitrary 50-paper wall.
    research_react_search_cap: int = 15       # max new papers per ReAct search_and_index call
    research_react_max_rounds_deep: int = 40  # deep-mode tool-round ceiling (recursion_limit = ×2)
    research_max_tokens: int = 32_768
    # A research project now holds multiple chats, each with its own paper collection
    # and its own in-flight slot. This caps how many of them may run AT ONCE. 1 keeps
    # today's one-run-per-project serialization (no new deadlock surface on the
    # research_papers upsert, no owner holding two credit reservations); the per-chat
    # keying is already in place, so raising this is a config change, not a rewrite.
    research_max_concurrent_runs_per_project: int = 1
    # Dynamic per-query "response spec" (loop engineering). When enabled, a planner
    # model refines the (possibly vague) request and decides the answer's structure
    # (outline / grouping / comparison table), injected as an ADVISORY block on top
    # of the static prompts. Opt-in so it can be A/B'd; off = today's behavior.
    # Auto corpus routing. Classifies each turn as none/collection/web/inside and
    # BINDS the toolset to that answer, so a turn needing no literature has no
    # search tool to reach for. Measured cause: 5 of 9 no-corpus queries in the
    # evaluation battery reached live web search, one of them "thanks, that's
    # helpful". Off → the user's explicit min/medium/max tier decides, as before.
    research_auto_corpus: bool = True
    research_router_model: str = "deepseek/deepseek-v4-flash-0731"  # one cheap JSON call
    research_router_max_tokens: int = 200

    # Wall-clock ceiling for one research turn. The ReAct step limit does not
    # bound TIME when every step is a web search: the battery produced a 655s
    # run, a 57-minute hang, and a 420s timeout that never answered. At this
    # point the loop is told to stop searching and write up what it has.
    research_turn_budget_s: float = 240.0

    research_planner_enabled: bool = False
    # Fallback model for planner JSON when the caller doesn't thread one in. At runtime
    # the research agent passes the UI-selected model, so this is the default used by
    # out-of-band callers (e.g. eval script) or if the UI model is missing.
    research_planner_model: str = "anthropic/claude-sonnet-5"  # reliable JSON (no retry tax); in MODEL_PRICING
    # Max output tokens for the planner spec. A cap, not a target — high so broad
    # reviews never truncate mid-JSON. Lower it if a UI-selected model rejects a 10k cap.
    research_planner_max_tokens: int = 10_000
    # LLMCompiler-style research loop. When enabled (and the planner produced a usable
    # search_plan DAG), the sequential ReAct loop is replaced by: plan → parallel search
    # execution (no LLM between searches) → optional bounded join/replan → synthesis.
    # Collapses ~5–7 sequential LLM round-trips to ~2 (3 with a replan). Off = today's
    # ReAct behavior (verbatim fallback), so it can be A/B'd dev-on / prod-off.
    # Requires research_planner_enabled (the planner emits the search_plan).
    research_compiler_enabled: bool = False
    # Max join→replan cycles after the first wave (the outer-loop "M" ceiling).
    # Event-triggered: the joiner only replans on a genuine coverage gap and is biased
    # toward "final", so this is a CEILING rarely reached, not a target. 2 gives
    # exploratory/complex queries up to two adaptive passes (≈3 waves worst case)
    # while keeping the common case fast; 1 was effectively one-shot (often 0 replans).
    research_compiler_max_replans: int = 3

    # Chat-with-PDF ("Ask with AI") retrieval — embedding + chunking + reranking.
    # Embeddings stay hosted (OpenRouter, zero box load). The reranker is a hosted
    # cross-encoder API (Cohere by default; Voyage/Jina are drop-in via the flags),
    # called behind a config-driven interface so a self-hosted SIE box could replace
    # it later without code changes. All inference is off-box — the 2 vCPU host only
    # parses/chunks PDFs and runs cheap numpy/BM25 candidate scoring.
    embed_model: str = "openai/text-embedding-3-small"  # OpenRouter embedding model for chunks + question
    chunk_max_chars: int = 1600          # ~400 tokens per chunk window
    chunk_overlap_chars: int = 320       # ~80 token overlap between adjacent chunks
    rerank_enabled: bool = False         # Safe rollout — off until a reranker key is set
    rerank_provider: str = "cohere"      # "cohere" | "voyage" | "jina"
    rerank_model: str = "rerank-v3.5"    # Provider-specific model id
    rerank_api_key: str = ""             # Reranker provider API key
    rerank_base_url: str = ""            # Optional override (e.g. self-hosted SIE score endpoint)
    rerank_candidates: int = 16          # Hybrid candidate pool size handed to the reranker
    rerank_top_k: int = 5                # Reranked chunks kept for LLM context

    # Research-mode "search inside the collection" tool (search_collection). Semantic
    # retrieval over papers ALREADY indexed for a project, so follow-up questions about
    # known papers answer from the collection instead of re-hitting Scholar/OpenAlex.
    # Reuses the same hosted embedding model + the rerank_* cross-encoder (gated by
    # rerank_enabled). These knobs are independent of the PDF rerank_* pool so they can
    # be tuned separately — abstract-level query↔abstract cosine runs LOWER than the
    # abstract↔abstract 0.62 the graph uses, so the floor/high thresholds are looser.
    collection_search_candidates: int = 16   # Hybrid candidate pool scored before rerank
    collection_search_top_k: int = 5         # Matches returned to the loop
    collection_search_floor: float = 0.30    # Min cosine to count as a real match (noise filter, NOT a gate)
    collection_search_high: float = 0.50     # Min top-match cosine to report coverage="high"
    # LLMCompiler routing: let the planner emit source="collection" tasks (semantic
    # lookup over already-indexed papers) alongside external Scholar/OpenAlex tasks in
    # the same search DAG. Kill-switch — when False, the planner isn't shown the
    # collection digest and any source="collection" task is coerced back to "external"
    # (every plan behaves exactly as it did before).
    research_collection_tasks_enabled: bool = True

    # Relevance-driven compiler funnel (Stage 0–3). The joiner judges coverage and
    # synthesis selects papers on objective↔abstract COSINE, not raw found-counts or
    # trimmed snippets. Invariant: control context by paper COUNT, never by trimming
    # an abstract. Full abstracts only ever reach small sets (Tier-2 shortlist + the
    # selected survivors).
    research_join_tau: float = 0.35           # cosine ≥ this = a "strong" (relevant) paper
    research_join_min_per_facet: int = 3      # K strong papers/facet → Tier-1 auto-final (no LLM)
    research_join_shortlist: int = 8          # top-N by cosine (FULL abstracts) to the Tier-2 LLM joiner
    research_select_tau: float = 0.32         # keep a paper for synthesis if cosine ≥ this
    research_select_min: int = 3              # floor — never starve the writer
    research_select_max: int = 25             # ceiling — replaces the old static [:40] cut
    research_select_refine_mode: str = "auto" # "off" | "auto" | "always" — Stage-2 LLM refine gate
    research_select_band_delta: float = 0.04  # τ±δ boundary band (ambiguity signal)
    research_select_band_trigger: int = 6     # ≥ this many straddlers in the band → cut is ambiguous
    research_select_redundancy_tau: float = 0.92  # max intra-set pairwise cosine → duplication present

    # Compiler wave sizing. The mid-run paper "budget" is NOT a user-facing cap in
    # the compiler — Stage-2 relevance selection trims the collection at the end, so
    # total size doesn't affect answer quality. Instead we cap EACH search TASK so a
    # single query can't pull a huge pile, and a wave = task_cap × (num facets). Kept
    # per-task (not per-wave-total) so every facet still gets enough candidates to
    # satisfy the joiner's per-facet "strong papers" requirement (else it would
    # replan forever). research_compiler_max_papers is a high SILENT safety ceiling
    # (stops searching and proceeds to synthesis — never shows a pause card).
    research_task_cap: int = 10           # max new papers fetched per external search task
    research_compiler_max_papers: int = 300  # silent stop ceiling (no pause card)

    # Answer-from-collection paper selection (tool-less synthesize_from_collection).
    # A tiny collection passes through whole; a larger one is filtered by an LLM over
    # the TITLES — it returns the DYNAMIC subset actually needed to answer the query
    # (1 if 1, none if none), and only those abstracts are sent. research_select_max
    # is a ceiling on that subset, not a target.
    research_answer_passthrough: int = 5    # ≤ this many → send all, skip the filter (>5 can carry noise)
    research_answer_title_limit: int = 250  # cap titles shown to the filter (cosine-prefilter beyond this)

    # ── deep_read: retrieval INSIDE papers, for agents ───────────────────────
    # Questions × papers multiplies retrievals, so the budget is a three-tier
    # cascade that mirrors the retrieval loop itself:
    #
    #   per (paper × question)  → how deep one retrieval goes
    #   per paper               → so one paper can't eat a whole multi-paper read
    #   per call                → scales with paper count, not a flat constant
    #   per turn                → total across EVERY deep_read call in one turn
    #
    # The per-turn tier is the structural one. A ReAct loop re-sends the whole
    # message list on every LLM call, and nothing trims history, so N reads cost
    # N(N+1)/2 × payload in cumulative input tokens. Bounding total retrieved
    # content per turn turns that back into N × budget — linear, not quadratic.
    # (Measured: 10 reads at the old caps ≈ 410k input tokens; 40 reads ≈ 5.3M.)
    deep_read_max_questions: int = 5
    deep_read_max_papers: int = 5          # papers deep-read in one tool call
    deep_read_chunks_per_query: int = 3    # retrieval depth per (paper × question)
    deep_read_chunks_per_paper: int = 8    # cap per paper, summed across its questions
    deep_read_max_chunks: int = 24         # hard ceiling; effective = per_paper × papers
    deep_read_chunk_chars: int = 2400      # per-chunk truncation (~375 words)
    # Measured with tiktoken: one chunk serializes to ~2710 chars ≈ 531 tokens, so
    # this is ~50k tokens ≈ 11-12 papers read end to end — a real literature review,
    # where 60k chars allowed only 3 papers and a single 5-paper call consumed 96%
    # of the turn. Charged against the SERIALIZED chunk, not just its text, so the
    # number means what it says (metadata is ~11% of a chunk and used to ride free).
    deep_read_turn_char_budget: int = 250000
    # No single call may take more than this share of what's LEFT, so an early
    # broad read cannot starve the follow-ups. Decays naturally (40% of the
    # remainder each time) and is floored at one paper, so a late call is never
    # too small to be worth making.
    deep_read_call_budget_fraction: float = 0.4

    # Chat attachments — how much extracted PDF text reaches the model. Was an
    # inline 8000 in three nodes, which kept ~9% of a real 88k-char paper and made
    # "draft from this paper" / "turn this paper into slides" quietly impossible.
    # ~80k chars ≈ 20k tokens: a whole single paper for most models, and only paid
    # on turns that actually carry a PDF.
    attachment_pdf_max_chars: int = 80000

    # Image generation — text→image, the mirror of `vision_model` above (which is
    # image→text and CANNOT produce pictures). Reached over the normal OpenRouter
    # chat/completions endpoint with `modalities: ["image", "text"]`; the PNG comes
    # back as a data URL on `choices[0].message.images[]`, not in `content`.
    # Billing note: a 1024×1024 render costs ~1290 output tokens ≈ $0.039, so this
    # is ~40× a normal chat turn — hence the approval gate and the concurrency cap.
    image_model: str = "google/gemini-2.5-flash-image"
    image_gen_timeout_seconds: int = 120   # renders routinely take 10-30s
    image_gen_max_concurrency: int = 2     # cost + rate-limit guard, per process
    image_gen_max_bytes: int = 12 * 1024 * 1024  # sanity ceiling on a decoded render
    # Renders one TURN may spend, per mode. The concurrency cap above bounds how many
    # run at once, not how many a turn asks for — a loop that keeps deciding another
    # figure would help has no other stop. deep_read is bounded by a four-tier budget
    # cascade for the same reason; this is the equivalent for images.
    image_gen_max_per_turn: int = 5

    # ── Editing-loop ceilings ────────────────────────────────────────────────
    # LangGraph counts SUPER-STEPS, and one ReAct cycle (model call + tool
    # execution) is two of them — so the usable number of tool-calling turns is
    # roughly half these values.
    #
    # MANUAL pauses at every mutating tool, so a long task is naturally split
    # across several segments and the old 50 (≈25 turns) is ample.
    #
    # AUTONOMOUS never pauses: reads, every edit, the verification pass
    # (check_references / compile_check / read_pdf) and the fixes that follow all
    # have to fit in ONE run. The same 50 meant a genuinely large request —
    # "add a related-work section citing eight papers, fix the broken refs, make
    # it compile" — could die mid-way with its edits already applied. Not
    # unlimited, though: this mode spends the user's credits with nobody
    # watching, so a stuck loop with no ceiling is an open-ended bill. The
    # ceiling is a backstop; `loop_guard` does the actual pacing by telling the
    # model how much room is left while it still has room to finish cleanly.
    editor_recursion_limit: int = 50
    # Longest a run may go without producing ANY event before it is ended with a
    # message the user can act on. The step ceilings bound work, not waiting. Must sit
    # above the slowest legitimately silent tool (compile 90s, figure render 120s).
    run_stall_timeout_s: float = 180.0
    # Longest gap between two streamed chunks from the model. Applies per LLM call; a
    # call that stalls before its first chunk is retried once (see services/llm.py).
    llm_stall_timeout_s: float = 45.0
    editor_recursion_limit_autonomous: int = 160

    # Firecrawl — page scraping. Google Patents results from SerpAPI carry only a
    # truncated snippet, so the full abstract is read off the patent page itself.
    # Unset key → the fetch tool reports "not configured" instead of failing a run.
    firecrawl_api_key: str = ""
    firecrawl_base_url: str = "https://api.firecrawl.dev/v2"
    firecrawl_timeout_ms: int = 30000     # per-page scrape budget sent to Firecrawl
    firecrawl_max_concurrency: int = 4    # parallel scrapes (credit + rate-limit guard)
    firecrawl_max_age_ms: int = 604800000  # serve a ≤7-day cached page — patents never change

    # Benchmark retrieval
    scholar_serp_api_key: str = ""       # SerpAPI key for Google Scholar
    review_benchmark_speed: int = 25     # Target benchmark papers for speed review (20-30)
    review_benchmark_depth: int = 25     # Target benchmark papers for depth review (TBD — will increase later)
    review_paper_max_chars: int = 60000  # Max chars of paper content sent to agents
    review_venue_benchmark_target: int = 5  # Target venue benchmark papers (global context)
    review_venue_benchmark_min: int = 2     # Min venue papers before giving up

    # Review caching
    use_existing_cache: bool = True      # Reuse cached review results for same paper+venue

    # Source control (push-to-main / version history) — temporarily disabled.
    # The feature needs S3 bucket versioning before it can ship; until then the
    # endpoints return 503 and the UI entry points are hidden. Set
    # SOURCE_CONTROL_ENABLED=true in .env to re-enable once the logic is built.
    source_control_enabled: bool = False

    # Observability — Sentry (errors) + LangSmith (LLM traces)
    sentry_dsn: str = ""
    sentry_environment: str = "development"
    sentry_traces_sample_rate: float = 0.2
    sentry_release: str = ""

    # Email / invite
    resend_api_key: str = ""
    app_url: str = "http://localhost:3000"

    # Resend sender. The domain here MUST be verified at resend.com/domains or
    # every send fails with "The <domain> domain is not verified" — which is
    # silent, since all our senders are best-effort. One setting so changing the
    # domain is a single edit rather than a grep across auth/invite/support/workshop.
    email_from: str = "noreply@sagitra.com"

    @property
    def email_from_branded(self) -> str:
        """`Sagitra <addr>` form, for mail a user reads in their inbox."""
        return f"Sagitra <{self.email_from}>"

    # Destination for in-app support + public contact submissions.
    support_email: str = "hello@sagitra.com"

    # Razorpay — Standard Checkout. Test keys (rzp_test_*) are safe to leave
    # unset locally; the payments router refuses to create orders when either
    # value is empty so we fail loudly instead of hitting Razorpay with blanks.
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    # Webhook signing secret — configured in the Razorpay dashboard when you
    # add the webhook endpoint. If empty, the webhook route refuses all
    # callbacks (returns 503) so we never grant credits on unverified events.
    razorpay_webhook_secret: str = ""
    # Razorpay Subscription Plan ids (created once in the Razorpay dashboard,
    # one per plan × billing cycle × currency). Used by create-subscription;
    # empty values make the endpoint refuse to create a subscription for that
    # combo. USD plans require Razorpay "International Payments" to be enabled
    # on the account.
    razorpay_plan_plus_monthly_inr: str = ""
    razorpay_plan_plus_annual_inr: str = ""
    razorpay_plan_pro_monthly_inr: str = ""
    razorpay_plan_pro_annual_inr: str = ""
    razorpay_plan_plus_monthly_usd: str = ""
    razorpay_plan_plus_annual_usd: str = ""
    razorpay_plan_pro_monthly_usd: str = ""
    razorpay_plan_pro_annual_usd: str = ""
    # Razorpay Offer ids for the influencer first-month discount (20% off the
    # FIRST charge only — create the Offer in the dashboard as "applicable on
    # first payment"). Razorpay subscription offers are PAYMENT-METHOD specific
    # (one offer per method), and a subscription carries only one offer_id, so we
    # store one id per (currency, method) and attach the one matching the method
    # the customer picks at checkout. UPI is India-only → no USD/UPI offer.
    # Empty = no discount for that combo (the code is ignored, full price).
    razorpay_offer_first_month_inr_card: str = ""
    razorpay_offer_first_month_inr_upi: str = ""
    razorpay_offer_first_month_usd_card: str = ""

    # Workshop registrations settle into a DIFFERENT bank account, so they use a
    # separate Razorpay account with its own keys and webhook secret. Never falls
    # back to the main keys: a silent fallback would route workshop money to the
    # subscription account. Empty → the workshop payment endpoints return 500.
    razorpay_workshop_key_id: str = ""
    razorpay_workshop_key_secret: str = ""
    razorpay_workshop_webhook_secret: str = ""

    # Public workshop registration is unauthenticated, so the register endpoint
    # (which creates a Razorpay order) is the abuse surface. Tight per-IP cap.
    rate_limit_workshop_register: str = "5/minute;30/hour"

    # TEMPORARY: overrides the per-seat workshop price (in paise, INR only) so
    # the payment flow can be exercised for ₹2 instead of full price. 0 = off.
    # Razorpay's INR minimum is 100 paise, so 200 is the sane test value.
    # Delete this and the block in app/services/workshops.py after testing.
    workshop_test_price_paise: int = 0

    # The public Contact form (login page) is unauthenticated and sends email,
    # so it is a spam surface. Tighter than signup.
    rate_limit_contact: str = "3/minute;15/hour"

    # GeoIP-based billing currency (see app/services/geo.py). `default` is used
    # when the lookup fails or the IP is private/localhost; `force` overrides
    # GeoIP entirely (set to "INR" or "USD" for local testing, "" = real GeoIP).
    geo_default_currency: str = "USD"
    geo_force_currency: str = ""

    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
        "http://localhost:3002",
        "https://claude-latex.vercel.app",
        "https://scholarsk.com",
        "https://www.scholarsk.com",
        "https://test.scholarsk.com",
        "https://sagitra.com",
        "https://www.sagitra.com",
        "https://test.sagitra.com",
    ]

    @model_validator(mode="after")
    def _keep_local_mode_local(self) -> "Settings":
        """Nothing on the user's computer reports to us or answers other sites,
        whatever else the environment says."""
        if self.local_mode:
            self.sentry_dsn = ""
            self.cors_origins = []
            # The real key is only in the gateway (app/local_gateway.py). Clients
            # refuse to be built without one, some of them at import.
            self.openrouter_api_key = "local-gateway"
            os.environ["LANGSMITH_TRACING"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"
        return self

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
