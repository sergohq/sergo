"""My notices: the console asks when it opens and when its window regains focus. Not for keys."""

from fastapi import APIRouter, Depends
from sqlalchemy import RowMapping

from .. import notices, schemas
from ..core.db import async_engine
from .deps import current_user

router = APIRouter(prefix="/v1")


@router.get("/me/notices", response_model=schemas.NoticeList)
async def my_notices(user: RowMapping = Depends(current_user)) -> dict:
    # begin, not connect: the read creates the credit account row if missing (credits.account)
    async with async_engine().begin() as conn:
        return {"items": await notices.for_person(conn, user)}
