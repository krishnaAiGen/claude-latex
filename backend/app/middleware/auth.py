import sentry_sdk
from fastapi import Depends, HTTPException, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db, AsyncSessionLocal
from app.services.auth import decode_token, get_user_by_id


async def get_current_user(
    authorization: str = Header(default=""),
) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid authorization header")

    token = authorization.removeprefix("Bearer ").strip()
    payload = decode_token(token)
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    # Short-lived session: the auth lookup needs the DB for only ~ms, so we do NOT
    # take a request-scoped `Depends(get_db)` connection that FastAPI would hold for
    # the WHOLE request. Long-lived SSE streams ( /chat/stream ) depend on this, and
    # with the old pattern each open stream pinned a pooled connection idle-in-transaction
    # for its entire lifetime (minutes) — exhausting the 30-connection pool. Opening +
    # closing a short session here releases the connection right after auth.
    async with AsyncSessionLocal() as db:
        user = await get_user_by_id(db, payload["sub"])
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        result = {
            "id": str(user.id),
            "email": user.email,
            "name": user.name,
            "is_admin": user.is_admin,
            "plan": user.plan,
        }

    sentry_sdk.set_user({
        "id": result["id"],
        "email": result["email"],
        "is_admin": result["is_admin"],
    })
    return result


async def get_admin_user(user: dict = Depends(get_current_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def require_project_role(min_role: str):
    """
    FastAPI dependency factory.  Returns a dependency that checks the calling
    user has at least `min_role` on the project specified by `project_id` in
    the path.

    Usage::

        @router.get("/projects/{project_id}/something")
        async def handler(
            project_id: str,
            user: dict = Depends(get_current_user),
            _role: str = Depends(require_project_role("editor")),
            db: AsyncSession = Depends(get_db),
        ): ...
    """
    async def _check(
        project_id: str,
        user: dict = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> str:
        from app.services.collaboration import require_role
        try:
            role = await require_role(db, project_id, user["id"], min_role)
            # End the transaction opened by that read. FastAPI keeps this
            # dependency's session open for the WHOLE request — on a streaming
            # route (chat/stream) that is minutes — and an open transaction
            # left idling gets killed by Postgres' idle-in-transaction timeout,
            # 500ing the request. Rollback returns the pooled connection to an
            # idle-outside-transaction state; the route's own queries open
            # fresh transactions as needed.
            await db.rollback()
            return role
        except PermissionError as e:
            sentry_sdk.capture_exception(e)
            print(f"[middleware.auth] PermissionError on project {project_id} for user {user.get('id')}: {e!r}")
            raise HTTPException(status_code=403, detail="You don't have permission to access this resource")

    return _check
