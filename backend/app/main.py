import logging

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import config
from .api.routes import api, public
from .db import SessionLocal, init_db

logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Mój Portfel", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(
    SessionMiddleware, secret_key=config.SECRET_KEY, session_cookie="portfel", max_age=60 * 60 * 24 * 30,
    same_site="lax", https_only=config.COOKIE_SECURE,
)
app.include_router(public)
app.include_router(api)


@app.on_event("startup")
def startup():
    init_db()
    if config.ENABLE_SCHEDULER and config.MARKET_DATA_PROVIDER != "offline":
        from apscheduler.schedulers.background import BackgroundScheduler

        from .services.marketdata import refresh_all

        def job():
            db = SessionLocal()
            try:
                refresh_all(db)
            finally:
                db.close()

        sched = BackgroundScheduler(daemon=True)
        sched.add_job(job, "interval", minutes=config.QUOTE_REFRESH_MINUTES, max_instances=1, coalesce=True)
        sched.add_job(job, "date")  # pierwsze odświeżenie zaraz po starcie
        sched.start()


@app.get("/api/health")
def health():
    return {"ok": True}


if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = config.FRONTEND_DIST / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(config.FRONTEND_DIST / "index.html")
