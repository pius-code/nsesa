from fastapi import FastAPI
import uvicorn
from core.lifespan import lifespan
from utils.swagger import custom_openapi
from routes import api_router
from fastapi.middleware.cors import CORSMiddleware
from middleware.auth import verify_token_middleware
from dotenv import load_dotenv
import os

load_dotenv()


IS_DEV = os.getenv("ENV") == "development"

from core.limiter import limiter
from slowapi.errors import RateLimitExceeded
from slowapi import _rate_limit_exceeded_handler

app = FastAPI(
    title="Nsesa Backend",
    description="Backend API for Nsesa application",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if IS_DEV else None,
    redoc_url=None,
)

from fastapi import Request
from fastapi.responses import JSONResponse
import traceback
from utils.logger import logger

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(
        f"Unhandled exception on {request.method} {request.url.path}: {str(exc)}\n{traceback.format_exc()}"
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred. Please try again later."},
    )


app.openapi = lambda: custom_openapi(app)
app.middleware("http")(verify_token_middleware)
app.include_router(api_router)

frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")

# Build the allowed origins list — always include localhost for local dev
# and explicitly add both the custom domain and the Render URL
allowed_origins = list({
    frontend_url,
    "http://localhost:3000",
    "https://nsesa.fathersjoytravel.com",
    "https://nsesa.onrender.com",
})

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def main():
    print("Hello from Nsesa-backend!")
    uvicorn.run("main:app", host="0.0.0.0", port=8080, reload=True)


if __name__ == "__main__":
    main()
