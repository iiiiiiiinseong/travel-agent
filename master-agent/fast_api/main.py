from fastapi import FastAPI
from fast_api.router import router

app = FastAPI(title="Master Agent API")

app.include_router(router.router)