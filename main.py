from fastapi import FastAPI
from tortoise.contrib.fastapi import register_tortoise
from core.db import TORTOISE_ORM
from api import analysis, auth, project

app = FastAPI(title="HUE Agent System")

# Include Routers
app.include_router(auth.router, prefix="/auth", tags=["Authentication"])
app.include_router(project.router, prefix="/projects", tags=["Projects"])
app.include_router(analysis.router, prefix="/analysis", tags=["Analysis"])  # ✅ ADD THIS LINE

# Register Tortoise ORM
register_tortoise(
    app,
    config=TORTOISE_ORM,
    generate_schemas=False, # We use Aerich for migrations
    add_exception_handlers=True,
)

@app.get("/")
async def root():
    return {"message": "HUE Multi-Agent System API is running"}