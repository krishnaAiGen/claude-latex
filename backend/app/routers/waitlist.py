from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.waitlist import WaitlistSignup


router = APIRouter()


class WaitlistRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    institution: str = Field(min_length=1, max_length=255)
    referrer: str = Field(min_length=1, max_length=500)
    position: str = Field(min_length=1, max_length=255)
    other_info: str | None = None


@router.post("/waitlist")
async def join_waitlist(body: WaitlistRequest, db: AsyncSession = Depends(get_db)):
    email = body.email.lower().strip()

    existing = await db.scalar(
        select(WaitlistSignup).where(WaitlistSignup.email == email)
    )
    if existing:
        raise HTTPException(status_code=409, detail="You're already on the waitlist")

    entry = WaitlistSignup(
        name=body.name.strip(),
        email=email,
        institution=body.institution.strip(),
        referrer=body.referrer.strip(),
        position=body.position.strip(),
        other_info=body.other_info.strip() if body.other_info else None,
    )
    db.add(entry)
    try:
        await db.commit()
    except IntegrityError:
        # Race: another request inserted the same email between the SELECT and the COMMIT.
        await db.rollback()
        raise HTTPException(status_code=409, detail="You're already on the waitlist")

    return {"message": "You're on the waitlist"}
