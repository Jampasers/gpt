"""
main.py — FastAPI entry point untuk ChatGPT Auto API.

Jalankan:
  uvicorn main:app --host 0.0.0.0 --port 8000 --reload

Docs:
  http://localhost:8000/docs
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.jobs import job_manager
from api.routes import router


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("Starting job manager...")
    await job_manager.start()
    yield
    log.info("Stopping job manager...")
    await job_manager.stop()


app = FastAPI(
    title="ChatGPT Auto API",
    description=(
        "REST API wrapper untuk ChatGPT Auto Signup + OAuth + Offer Checker.\n\n"
        "Auth: `X-API-Key` header (kosongkan API_KEY di .env untuk disable)."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api/v1")


@app.get("/")
def root():
    return {
        "name": "ChatGPT Auto API",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/api/v1/health",
    }