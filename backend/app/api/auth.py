"""Token sign-in for browsers (see core/auth.py).

GET  /api/auth/check   is a token required, and does this request carry a valid one?
POST /api/auth/login   present the token; on success it is kept in an HttpOnly cookie
POST /api/auth/logout  forget the cookie
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.core.auth import COOKIE_NAME, presented_token, token_matches
from app.core.config import Settings, get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_MAX_AGE_S = 7 * 24 * 3600


class AuthCheck(BaseModel):
    required: bool
    authorized: bool


class LoginIn(BaseModel):
    token: str = Field(min_length=1, max_length=256)


@router.get("/check", response_model=AuthCheck)
async def check(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> AuthCheck:
    token = settings.api_token.get_secret_value()
    if not token:
        return AuthCheck(required=False, authorized=True)
    return AuthCheck(required=True, authorized=token_matches(presented_token(request.scope), token))


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    token = settings.api_token.get_secret_value()
    if token and not token_matches(body.token, token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong access token")
    if token:
        forwarded = request.headers.get("x-forwarded-proto", "")
        response.set_cookie(
            COOKIE_NAME,
            token,
            max_age=COOKIE_MAX_AGE_S,
            httponly=True,  # page scripts cannot read it
            samesite="strict",
            secure=request.url.scheme == "https" or forwarded == "https",
            path="/",
        )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")
