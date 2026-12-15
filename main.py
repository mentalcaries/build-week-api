from fastapi import FastAPI

from app.routers.reviews import router as reviews_router

app = FastAPI()
app.include_router(reviews_router)


@app.get("/health")
async def root():
    return {"message": "Server is running"}
