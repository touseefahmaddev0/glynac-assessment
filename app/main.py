from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import db
from .routers import audit, clients, transactions


@asynccontextmanager
async def lifespan(_):
    db.init()
    yield


app = FastAPI(title="Tenant Ledger", lifespan=lifespan)
for r in (transactions.router, clients.router, audit.router):
    app.include_router(r)
