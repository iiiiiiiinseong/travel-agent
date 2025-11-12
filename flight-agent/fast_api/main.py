from fastapi import FastAPI
from fast_api.router import router

app = FastAPI(title="Google Flight Agent API")  # <-- 반드시 변수 이름이 app 이어야 함

app.include_router(router.router)