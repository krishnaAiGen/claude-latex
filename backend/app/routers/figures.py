"""Figure Studio router — AI diagram/figure generation for writing mode.

Single endpoint: POST /projects/{project_id}/figures/generate. It assembles
context by scope (whole paper / section / selection / freeform), plans a diagram
prompt, renders it with the image model, bills the owner, and returns the PNG as
base64. Insertion into the project is done client-side via the existing
/files/upload path + the editor's insert event — no insert endpoint here.

Feature-flagged: returns 404 unless settings.figures_enabled.
"""
import base64
import logging
import re
from uuid import uuid4

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user
from app.routers.files import _get_owner_id  # reuse the project-access/owner helper
from app.services import document_store, figure_gen
from app.services.figure_gen import FigureGenError, IMAGE_TOKENS_PER_IMAGE
from app.utils.section_extractor import extract_sections

logger = logging.getLogger(__name__)
router = APIRouter()

# Cap the text handed to the planner so a huge paper can't balloon planner cost.
_MAX_CONTEXT_CHARS = 8000
_LINE_NUM_RE = re.compile(r"(?m)^\s*\d+\t")


class FigureGenerateRequest(BaseModel):
    scope: str  # "paper" | "section" | "selection" | "freeform"
    style: str = figure_gen.DEFAULT_STYLE
    prompt: str = ""            # author notes (all scopes) / the prompt itself (freeform)
    selection_text: str = ""    # scope="selection"
    section_name: str = ""      # scope="section"
    prev_image_base64: str = "" # refine: previous image to edit
    instruction: str = ""       # refine: what to change


def _denumber(text: str) -> str:
    """Strip the leading `<n>\\t` line-number prefixes section_extractor emits."""
    return _LINE_NUM_RE.sub("", text)


async def _assemble_context(
    db: AsyncSession, owner_id: str, project_id: str, body: FigureGenerateRequest
) -> str:
    """Build the source text the planner turns into a diagram spec."""
    if body.scope == "selection":
        return body.selection_text.strip()

    content, _, _ = await document_store.aread_primary_document(owner_id, project_id)
    if body.scope == "section" and body.section_name.strip():
        return _denumber(extract_sections(content, [body.section_name.strip()]))[:_MAX_CONTEXT_CHARS]

    # scope == "paper": prefer the informative sections, fall back to the doc head.
    trimmed = _denumber(
        extract_sections(content, ["abstract", "introduction", "method", "approach", "architecture"])
    )
    return trimmed[:_MAX_CONTEXT_CHARS]


@router.post("/projects/{project_id}/figures/generate")
async def generate_figure(
    project_id: str,
    body: FigureGenerateRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not settings.figures_enabled:
        raise HTTPException(status_code=404, detail="Not found")

    owner_id = await _get_owner_id(db, project_id, user["id"])

    # Bill the project owner; gate concurrent spend with a reservation.
    from app.services.usage_tracker import (
        check_quota,
        void_reservation,
        record_usage,
        usage_billed_user_id_ctx,
    )
    allowed, _, reason, reservation_id, billed_uid = await check_quota(
        user["id"], project_id=project_id
    )
    if not allowed:
        msg = (
            "You're out of credits. Redeem a coupon or pick a plan to keep generating figures."
            if reason == "no_coupon"
            else "No credits remaining. Top up or add a coupon to continue."
        )
        raise HTTPException(
            status_code=402, detail={"code": "out_of_credits", "reason": reason, "message": msg}
        )
    usage_billed_user_id_ctx.set(billed_uid)

    try:
        # 1. Build the image prompt (planner skipped for freeform).
        if body.scope == "freeform":
            if not body.prompt.strip():
                raise HTTPException(status_code=400, detail="A prompt is required for freeform figures.")
            image_prompt = figure_gen.compose_freeform_prompt(body.prompt, body.style)
        else:
            context_text = await _assemble_context(db, owner_id, project_id, body)
            if not context_text.strip():
                raise HTTPException(status_code=400, detail="No text found to base the figure on.")
            image_prompt, plan_usage = await figure_gen.plan_figure_prompt(
                context_text, body.style, user_notes=body.prompt,
            )
            await record_usage(
                user["id"], project_id, "writing", "figure_plan",
                settings.image_planner_model,
                getattr(plan_usage, "prompt_tokens", 0) or 0,
                getattr(plan_usage, "completion_tokens", 0) or 0,
                billed_user_id=billed_uid,
            )

        # 2. Render the image (refine when a previous image is supplied).
        png_bytes, img_usage = await figure_gen.generate_figure_image(
            image_prompt,
            prev_image_base64=body.prev_image_base64 or None,
            instruction=body.instruction or None,
        )

        # 3. Bill the image call. Synthesize per-image tokens if usage is absent so
        #    the charge is right instead of falling through to the fallback rate.
        img_out = getattr(img_usage, "completion_tokens", 0) or IMAGE_TOKENS_PER_IMAGE
        await record_usage(
            user["id"], project_id, "writing", "figure_gen",
            settings.image_model,
            getattr(img_usage, "prompt_tokens", 0) or 0,
            img_out,
            billed_user_id=billed_uid,
        )
    except FigureGenError as e:
        logger.warning("[figures] generation failed for project=%s: %r", project_id, e)
        raise HTTPException(status_code=502, detail="Figure generation failed. Please try again.")
    except HTTPException:
        raise
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.exception("[figures] unexpected error")
        raise HTTPException(status_code=500, detail="Figure generation error.")
    finally:
        await void_reservation(reservation_id)

    return {
        "figure_id": uuid4().hex[:12],
        "image_base64": base64.b64encode(png_bytes).decode(),
        "prompt_used": image_prompt,
    }
