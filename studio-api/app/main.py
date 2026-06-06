from fastapi import FastAPI
from contextlib import asynccontextmanager
from app.core.database import engine, Base
from app.api.v1 import projects, tasks, tools, pipelines, sse, upload


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    # Shutdown
    await engine.dispose()


app = FastAPI(
    title="OpenMontage Studio API",
    version="0.2.0-alpha",
    lifespan=lifespan,
)

app.include_router(projects.router, prefix="/api/v1")
app.include_router(tasks.router, prefix="/api/v1")
app.include_router(tools.router, prefix="/api/v1")
app.include_router(pipelines.router, prefix="/api/v1")
app.include_router(upload.router, prefix="/api/v1")
app.include_router(sse.router)


@app.get("/health")
async def health_check():
    return {"status": "healthy", "version": "0.2.0-alpha"}


@app.get("/health/engines")
async def engines_health():
    # Phase 3: integrate real engine health checks
    return {
        "hyperframes": "healthy",
        "remotion": "degraded",
        "ffmpeg": "healthy",
    }
