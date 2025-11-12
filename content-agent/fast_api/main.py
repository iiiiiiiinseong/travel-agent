from fastapi import FastAPI
from fast_api.router import router

app = FastAPI(title="Content Agent API")

app.include_router(router.router)
