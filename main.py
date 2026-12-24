import os
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

app = FastAPI()
security = HTTPBearer()

API_TOKEN = os.getenv("AUDIT_API_TOKEN", "change-me-in-production")

def verify_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    if credentials.credentials != API_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing token",
        )
    return credentials.credentials

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.post("/audit", dependencies=[Depends(verify_token)])
def run_audit(payload: dict):
    return {
        "received": payload,
        "status": "success",
        "message": "Connected to Python API!",
    }