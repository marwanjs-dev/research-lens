import fastapi

from researchlens_backend.core.config import settings

# Create a FastAPI application instance
app = fastapi.FastAPI(title="ResearchLens API", version="1.0.0")


@app.get("/health", response_model=dict[str, str])
def get_health_status() -> dict[str, str]:
    """
    Get the health status of the application.

    Returns:
        dict: A dictionary containing the health status.
    """
    return {"status": "healthy", "service": settings.service_name}
