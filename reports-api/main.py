import os
import json
import uuid
import time
from datetime import datetime, date
from typing import Optional, Dict, Any

import httpx
import redis
import jwt
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

KEYCLOAK_URL = os.getenv("KEYCLOAK_URL", "http://keycloak:8080")
KEYCLOAK_REALM = os.getenv("KEYCLOAK_REALM", "reports-realm")
KEYCLOAK_CLIENT_ID = os.getenv("KEYCLOAK_CLIENT_ID", "reports-frontend")

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

CLICKHOUSE_ENABLED = os.getenv("CLICKHOUSE_ENABLED", "false").lower() == "true"
CLICKHOUSE_HOST = os.getenv("CLICKHOUSE_HOST", "clickhouse")
CLICKHOUSE_PORT = int(os.getenv("CLICKHOUSE_PORT", "8123"))
CLICKHOUSE_DB = os.getenv("CLICKHOUSE_DB", "reports")

COOKIE_NAME = "bionicpro_session"
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", "86400"))

rds = redis.from_url(REDIS_URL, decode_responses=True)

app = FastAPI(title="BionicPRO Reports API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ExchangeRequest(BaseModel):
    code: str
    code_verifier: str
    redirect_uri: str

def token_endpoint() -> str:
    return f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/token"

def jwks_uri() -> str:
    return f"{KEYCLOAK_URL}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/certs"

_JWKS_CACHE: Dict[str, Any] = {"keys": None, "ts": 0}
_JWKS_TTL = 300

async def get_jwks() -> Dict[str, Any]:
    now = int(time.time())
    if _JWKS_CACHE["keys"] is not None and (now - int(_JWKS_CACHE["ts"])) < _JWKS_TTL:
        return _JWKS_CACHE["keys"]

    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(jwks_uri())
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail=f"JWKS fetch failed: {r.status_code}")

    data = r.json()
    _JWKS_CACHE["keys"] = data
    _JWKS_CACHE["ts"] = now
    return data

async def verify_and_extract_username(access_token: str) -> str:
    try:
        header = jwt.get_unverified_header(access_token)
        kid = header.get("kid")
        if not kid:
            raise HTTPException(status_code=401, detail="JWT kid missing")

        jwks = await get_jwks()
        jwk = next((k for k in (jwks.get("keys") or []) if k.get("kid") == kid), None)
        if not jwk:
            raise HTTPException(status_code=401, detail="No matching JWK for token kid")

        public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        claims = jwt.decode(
            access_token,
            public_key,
            algorithms=["RS256"],
            options={"verify_aud": False, "verify_iss": False},
        )
        username = claims.get("preferred_username") or claims.get("sub")
        if not username:
            raise HTTPException(status_code=401, detail="Username not found in token claims")
        return username
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.PyJWTError as e:
        raise HTTPException(status_code=401, detail=f"Token verify failed: {str(e)}")

def store_session(session_id: str, payload: dict):
    rds.setex(f"sess:{session_id}", SESSION_TTL_SECONDS, json.dumps(payload))

def load_session(session_id: str) -> Optional[dict]:
    raw = rds.get(f"sess:{session_id}")
    return json.loads(raw) if raw else None

def get_username_from_session(sess: dict) -> str:
    return sess.get("username") or "unknown"

def get_clickhouse_client():
    if not CLICKHOUSE_ENABLED:
        return None
    import clickhouse_connect
    return clickhouse_connect.get_client(
        host=CLICKHOUSE_HOST,
        port=CLICKHOUSE_PORT,
        database=CLICKHOUSE_DB,
        connect_timeout=3,
        send_receive_timeout=10,
    )

def ensure_schema(ch):
    ch.command("CREATE DATABASE IF NOT EXISTS reports")
    ch.command(
        """
        CREATE TABLE IF NOT EXISTS reports.mart_user_daily (
          username String,
          day Date,
          events UInt32,
          avg_signal_quality Float32
        )
        ENGINE = MergeTree
        PARTITION BY toYYYYMM(day)
        ORDER BY (username, day)
        """
    )

@app.post("/auth/exchange")
async def auth_exchange(req: ExchangeRequest, response: Response):
    data = {
        "grant_type": "authorization_code",
        "client_id": KEYCLOAK_CLIENT_ID,
        "code": req.code,
        "redirect_uri": req.redirect_uri,
        "code_verifier": req.code_verifier,
    }

    async with httpx.AsyncClient(timeout=10) as client:
        token_resp = await client.post(token_endpoint(), data=data)

    if token_resp.status_code != 200:
        raise HTTPException(status_code=401, detail=token_resp.text)

    tokens = token_resp.json()
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    id_token = tokens.get("id_token")

    if not access_token or not refresh_token:
        raise HTTPException(status_code=500, detail="Missing tokens in response")

    username = await verify_and_extract_username(access_token)

    session_id = str(uuid.uuid4())
    store_session(
        session_id,
        {
            "username": username,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "id_token": id_token,
            "created_at": datetime.utcnow().isoformat() + "Z",
        },
    )

    response.set_cookie(
        key=COOKIE_NAME,
        value=session_id,
        httponly=True,
        samesite="strict",
        secure=False,
        path="/",
        max_age=SESSION_TTL_SECONDS,
    )
    return {"ok": True}

@app.get("/auth/me")
async def auth_me(request: Request):
    sid = request.cookies.get(COOKIE_NAME)
    if not sid:
        return {"authenticated": False}
    sess = load_session(sid)
    if not sess:
        return {"authenticated": False}
    return {"authenticated": True, "username": get_username_from_session(sess)}

@app.post("/auth/logout")
async def auth_logout(request: Request, response: Response):
    sid = request.cookies.get(COOKIE_NAME)
    if sid:
        rds.delete(f"sess:{sid}")
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}

@app.get("/reports")
async def get_reports(request: Request, format: str = "csv", from_day: Optional[str] = None, to_day: Optional[str] = None):
    sid = request.cookies.get(COOKIE_NAME)
    if not sid:
        raise HTTPException(status_code=401, detail="Not authenticated")

    sess = load_session(sid)
    if not sess:
        raise HTTPException(status_code=401, detail="Session expired")

    username = get_username_from_session(sess)

    if not CLICKHOUSE_ENABLED:
        raise HTTPException(status_code=503, detail="OLAP disabled (run task2 stack)")

    try:
        ch = get_clickhouse_client()
        ensure_schema(ch)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unavailable: {str(e)}")

    where = "WHERE username = %(username)s"
    params = {"username": username}

    if from_day:
        params["from_day"] = date.fromisoformat(from_day)
        where += " AND day >= %(from_day)s"
    if to_day:
        params["to_day"] = date.fromisoformat(to_day)
        where += " AND day <= %(to_day)s"

    rows = ch.query(
        f"""
        SELECT username, day, events, avg_signal_quality
        FROM reports.mart_user_daily
        {where}
        ORDER BY day ASC
        """,
        parameters=params,
    ).result_rows

    csv = "username,day,events,avg_signal_quality\n"
    for u, d, e, a in rows:
        csv += f"{u},{d},{e},{a}\n"
    return Response(content=csv, media_type="text/csv")
