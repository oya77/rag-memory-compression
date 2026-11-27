"""提供读取一份历史并运行序列化对照结果的入口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.memory.experiments.schemas import ExperimentRequest
from app.ai.memory.experiments.service import run_experiment
from app.core.database.session import get_db
from app.core.responses.response import ok

router = APIRouter(tags=["压缩实验"])


@router.post("/memory-experiments/run")
async def run(payload: ExperimentRequest, db: Annotated[AsyncSession, Depends(get_db)]):
    return ok(await run_experiment(db, payload))
