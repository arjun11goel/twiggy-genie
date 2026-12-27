from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..geo import CITY_CENTRES, SERVICE_RADIUS_KM, distance_km, normalise_city
from ..guardrails import normalise_allergens
from ..models import ApiToken, Profile, User
from ..schemas import Diet
from ..security import (
    SESSION_COOKIE,
    CurrentUser,
    Db,
    RateLimiter,
    client_ip,
    hash_password,
    issue_token,
    request_token,
    revoke_token,
    verify_password,
)

router = APIRouter(prefix="/api")

_login_by_ip = RateLimiter(limit=20, window_seconds=60)
_login_by_email = RateLimiter(limit=8, window_seconds=60)
_eval_limit = RateLimiter(limit=300, window_seconds=60)


class ProfileIn(BaseModel):
    diet: Diet = "nonveg"
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=20)
    budget: Annotated[int, Field(ge=1, le=100_000)] | None = None
    city: str = "Bengaluru"
    address: str = Field(default="", max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("diet", mode="before")
    @classmethod
    def _diet_spelling(cls, value):
        if not isinstance(value, str):
            return value
        key = value.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
        return {"vegetarian": "veg", "nonvegetarian": "nonveg", "eggitarian": "eggetarian"}.get(key, key)

    @field_validator("city")
    @classmethod
    def _known_city(cls, value: str) -> str:
        return normalise_city(value)

    @field_validator("allergens")
    @classmethod
    def _allergen_tags(cls, value: list[str]) -> list[str]:
        return normalise_allergens(value)

    @model_validator(mode="after")
    def _location(self):
        centre = CITY_CENTRES[self.city]
        if self.lat is None or self.lng is None:
            self.lat, self.lng = centre
        elif distance_km(self.lat, self.lng, *centre) > SERVICE_RADIUS_KM:
            raise ValueError(f"That location is outside {self.city}")
        self.address = " ".join(self.address.split()) or f"{self.city} city centre"
        return self


class SignupIn(ProfileIn):
    name: str = Field(min_length=1, max_length=80)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class ProfileOut(BaseModel):
    diet: Diet
    allergens: list[str]
    budget: int | None
    city: str
    address: str
    lat: float
    lng: float


class UserOut(BaseModel):
    id: str
    name: str
    email: str | None
    profile: ProfileOut


class TokenOut(BaseModel):
    token: str


def _user_out(user: User) -> UserOut:
    p = user.profile
    return UserOut(
        id=user.id,
        name=user.name,
        email=user.email,
        profile=ProfileOut(
            diet=p.diet,
            allergens=p.allergens,
            budget=p.budget,
            city=p.city,
            address=p.address,
            lat=p.lat,
            lng=p.lng,
        ),
    )


def _profile_values(data: ProfileIn) -> dict:
    return data.model_dump(include=set(ProfileIn.model_fields))


def _start_session(db, user: User, response: Response) -> None:
    settings = get_settings()
    token = issue_token(db, user.id, "session", settings.session_days)
    db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


@router.post("/auth/signup", status_code=201)
def signup(data: SignupIn, request: Request, response: Response, db: Db) -> UserOut:
    _login_by_ip.check(client_ip(request))
    user = User(
        name=data.name.strip(),
        email=data.email.lower(),
        password_hash=hash_password(data.password),
        profile=Profile(**_profile_values(data)),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An account with this email already exists. Log in instead.") from None
    _start_session(db, user, response)
    return _user_out(user)


@router.post("/auth/login")
def login(data: LoginIn, request: Request, response: Response, db: Db) -> UserOut:
    email = data.email.lower()
    _login_by_ip.check(client_ip(request))
    _login_by_email.check(email)
    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(data.password, user.password_hash if user else None):
        raise HTTPException(401, "Email or password is incorrect")
    _start_session(db, user, response)
    return _user_out(user)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Db) -> None:
    if token := request_token(request):
        revoke_token(db, token)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
def me(user: CurrentUser) -> UserOut:
    return _user_out(user)


@router.put("/profile")
def update_profile(data: ProfileIn, user: CurrentUser, db: Db) -> UserOut:
    for key, value in _profile_values(data).items():
        setattr(user.profile, key, value)
    db.commit()
    return _user_out(user)


@router.post("/tokens", status_code=201)
def create_mcp_token(user: CurrentUser, db: Db) -> TokenOut:
    """Issue a token for an MCP client. The previous one stops working."""
    for old in db.scalars(select(ApiToken).where(ApiToken.user_id == user.id, ApiToken.kind == "mcp")):
        db.delete(old)
    token = issue_token(db, user.id, "mcp", get_settings().mcp_token_days, "MCP client")
    db.commit()
    return TokenOut(token=token)


class EvalProfileIn(ProfileIn):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]


@router.post("/eval/token")
def eval_token(data: EvalProfileIn, request: Request, db: Db) -> TokenOut:
    """Contract endpoint for automated tests: create a fresh user with this profile and return a token."""
    _eval_limit.check(client_ip(request))
    user = User(name="Eval user", is_eval=True, profile=Profile(**_profile_values(data)))
    db.add(user)
    db.flush()
    token = issue_token(db, user.id, "eval", 30, "eval")
    db.commit()
    return TokenOut(token=token)
