"""Loopback-oriented API; lifespan owns the client used for trusted origins."""

from contextlib import asynccontextmanager

import httpx2 as httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from supplylens.contracts import origin
from supplylens.service import Service
from supplylens.transport import HTTPSource


def create_app(service=None, alpha="http://127.0.0.1:9001", beta="http://127.0.0.1:9002"):
    origins = {"alpha": origin(alpha), "beta": origin(beta)}

    @asynccontextmanager
    async def lifespan(app):
        if service is not None:
            app.state.service = service
            try:
                yield
            finally:
                await service.aclose()
        else:
            async with httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
            ) as client:
                app.state.service = Service(
                    {name: HTTPSource(client, url) for name, url in origins.items()}
                )
                try:
                    yield
                finally:
                    await app.state.service.aclose()

    app = FastAPI(title="SupplyLens", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def no_store(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/v1/offers/{sku}")
    async def offers(sku: str):
        try:
            code, body = await app.state.service.offers(sku)
        except ValueError:
            return JSONResponse({"error": "invalid_sku"}, status_code=422)
        return JSONResponse(body, status_code=code)

    return app
