from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from secrets import token_urlsafe
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import SESSION_TTL, check_csrf, dummy_hash, new_session, token_hash, valid_password
from app.config import Settings
from app.db import make_session_factory
from app.listings import KOLKATA, DraftFields, buyer_listings
from app.models import Listing, LoginSession, User

ROOT = Path(__file__).parent
router = APIRouter()
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.filters["local_time"] = lambda value: value.astimezone(KOLKATA).strftime(
    "%d %b %Y, %H:%M"
)
templates.env.filters["price"] = lambda paise: f"{paise // 100:,}.{paise % 100:02d}"


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.sessions() as db:
        yield db


DB = Annotated[Session, Depends(get_db)]
CSRF = Annotated[str, Form()]


def cookie_name(request: Request, name: str) -> str:
    return f"__Host-{name}" if request.app.state.settings.cookie_secure else name


def set_cookie(request: Request, response, name: str, value: str, max_age: int):
    response.set_cookie(
        cookie_name(request, name), value, max_age=max_age, httponly=True,
        secure=request.app.state.settings.cookie_secure, samesite="lax", path="/",
    )


def delete_cookie(request: Request, response, name: str):
    response.delete_cookie(
        cookie_name(request, name), path="/", httponly=True,
        secure=request.app.state.settings.cookie_secure, samesite="lax",
    )


def current_user(request: Request, db: DB):
    token = request.cookies.get(cookie_name(request, "farmly_session"), "")
    if token:
        login = db.get(LoginSession, token_hash(token))
        if login and login.expires_at > datetime.now(UTC):
            user = db.get(User, login.user_id)
            if user and user.active:
                return user, login
    return None


Account = Annotated[tuple[User, LoginSession] | None, Depends(current_user)]


def require(account: tuple[User, LoginSession] | None, role: str | None = None) -> tuple[User, LoginSession]:
    if not account:
        raise HTTPException(303, headers={"Location": "/login"})
    if role and account[0].role != role:
        raise HTTPException(403, "This action is restricted to the other account role.")
    return account


def redirect(url: str):
    return RedirectResponse(url, status_code=303)


def page(request: Request, template: str, account=None, status: int = 200, **context):
    return templates.TemplateResponse(
        request, template,
        {"user": account[0] if account else None,
         "csrf": account[1].csrf_token if account else None, **context},
        status_code=status, headers={"Cache-Control": "no-store"},
    )


def home_for(user: User) -> str:
    return "/farmer" if user.role == "farmer" else "/browse"


@router.get("/health")
def health(db: DB):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}


@router.get("/")
def home(account: Account):
    return redirect(home_for(account[0]) if account else "/login")


@router.get("/login")
def login_page(request: Request, account: Account):
    if account:
        return redirect(home_for(account[0]))
    csrf = request.cookies.get(cookie_name(request, "farmly_login_csrf")) or token_urlsafe(32)
    response = page(request, "login.html", form_token=csrf)
    set_cookie(request, response, "farmly_login_csrf", csrf, 1800)
    return response


@router.post("/login")
def login(
    request: Request, db: DB, login: Annotated[str, Form()] = "", password: Annotated[str, Form()] = "",
    csrf_token: CSRF = "",
):
    check_csrf(request.cookies.get(cookie_name(request, "farmly_login_csrf"), ""), csrf_token)
    identifier = login.strip().lower()
    user = None
    if 0 < len(identifier) <= 100 and "\0" not in identifier:
        user = db.scalar(select(User).where(User.login == identifier))
    if not valid_password(password, user.password_hash if user else dummy_hash) or not user or not user.active:
        return page(request, "login.html", status=401, form_token=csrf_token,
                    error="Check your login and password.")
    old_token = request.cookies.get(cookie_name(request, "farmly_session"))
    if old_token:
        old_session = db.get(LoginSession, token_hash(old_token))
        if old_session:
            db.delete(old_session)
    token = new_session(db, user.id)
    response = redirect(home_for(user))
    db.commit()
    set_cookie(request, response, "farmly_session", token, int(SESSION_TTL.total_seconds()))
    delete_cookie(request, response, "farmly_login_csrf")
    return response


@router.post("/logout")
def logout(request: Request, db: DB, account: Account, csrf_token: CSRF = ""):
    _, session = require(account)
    check_csrf(session.csrf_token, csrf_token)
    db.delete(session)
    db.commit()
    response = redirect("/login")
    delete_cookie(request, response, "farmly_session")
    return response


def owned_listing(db: Session, user: User, listing_id: int, *, lock: bool = False) -> Listing:
    query = select(Listing).where(Listing.id == listing_id, Listing.farmer_id == user.id)
    listing = db.scalar(query.with_for_update() if lock else query)
    if listing is None:
        raise HTTPException(404, "Listing not found.")
    return listing


@router.get("/farmer")
def dashboard(request: Request, db: DB, account: Account):
    user, _ = require(account, "farmer")
    listings = db.scalars(select(Listing).where(Listing.farmer_id == user.id)
                          .order_by(Listing.created_at.desc(), Listing.id.desc())).all()
    return page(request, "dashboard.html", account, listings=listings)


@router.get("/farmer/listings/new")
def new_listing(request: Request, account: Account):
    require(account, "farmer")
    return page(request, "editor.html", account, values={}, action="/farmer/listings")


@router.get("/farmer/listings/{listing_id}")
def review_listing(request: Request, db: DB, account: Account, listing_id: int):
    user, _ = require(account, "farmer")
    return page(request, "review.html", account, listing=owned_listing(db, user, listing_id))


def require_draft(listing: Listing):
    if listing.status != "draft":
        raise HTTPException(409, "Only drafts can be edited or published.")


@router.get("/farmer/listings/{listing_id}/edit")
def edit_listing(request: Request, db: DB, account: Account, listing_id: int):
    user, _ = require(account, "farmer")
    listing = owned_listing(db, user, listing_id)
    require_draft(listing)
    values = {
        "crop": listing.crop, "locality": listing.locality, "notes": listing.notes,
        "pickup_instructions": listing.pickup_instructions, "total_kg": listing.total_kg,
        "price_rupees": templates.env.filters["price"](listing.price_paise).replace(",", ""),
        "pickup_start": listing.pickup_start.astimezone(KOLKATA).isoformat(timespec="minutes")[:16],
        "pickup_end": listing.pickup_end.astimezone(KOLKATA).isoformat(timespec="minutes")[:16],
    }
    return page(request, "editor.html", account, values=values, action=request.url.path)


async def draft_form(request: Request):
    async with request.form() as form:
        return {key: form.get(key, "") for key in (*DraftFields.model_fields, "csrf_token")}


@router.post("/farmer/listings")
def create_listing(request: Request, db: DB, account: Account, values: Annotated[dict, Depends(draft_form)]):
    return save_listing(request, db, account, values)


@router.post("/farmer/listings/{listing_id}/edit")
def update_listing(
    request: Request, db: DB, account: Account, listing_id: int, values: Annotated[dict, Depends(draft_form)],
):
    return save_listing(request, db, account, values, listing_id)


def save_listing(
    request: Request, db: Session, account: tuple[User, LoginSession] | None,
    values: dict, listing_id: int | None = None,
):
    user, session = require(account, "farmer")
    submitted = values.pop("csrf_token")
    check_csrf(session.csrf_token, submitted if isinstance(submitted, str) else "")
    listing = None
    if listing_id is not None:
        listing = owned_listing(db, user, listing_id, lock=True)
        require_draft(listing)
    try:
        fields = DraftFields.model_validate(values)
    except ValidationError as error:
        messages = [
            (item["loc"][0].replace("_", " ").capitalize() if item["loc"] else "Pickup window",
             item["msg"].removeprefix("Value error, "))
            for item in error.errors()
        ]
        return page(request, "editor.html", account, status=422, errors=messages,
                    values=values, action=request.url.path)
    if listing is None:
        listing = Listing(farmer_id=user.id, **fields.columns())
        db.add(listing)
    else:
        for key, value in fields.columns().items():
            setattr(listing, key, value)
    db.flush()
    listing_id = listing.id
    db.commit()
    return redirect(f"/farmer/listings/{listing_id}")


@router.post("/farmer/listings/{listing_id}/publish")
def publish(db: DB, account: Account, listing_id: int, csrf_token: CSRF = ""):
    user, session = require(account, "farmer")
    check_csrf(session.csrf_token, csrf_token)
    listing = owned_listing(db, user, listing_id, lock=True)
    require_draft(listing)
    if listing.pickup_start <= datetime.now(UTC):
        raise HTTPException(409, "Update the draft to use a future pickup window before publishing.")
    listing.status = "published"
    db.commit()
    return redirect(f"/farmer/listings/{listing_id}")


@router.post("/farmer/listings/{listing_id}/close")
def close(db: DB, account: Account, listing_id: int, csrf_token: CSRF = ""):
    user, session = require(account, "farmer")
    check_csrf(session.csrf_token, csrf_token)
    listing = owned_listing(db, user, listing_id, lock=True)
    if listing.status != "published":
        raise HTTPException(409, "Only published listings can be closed.")
    listing.status = "closed"
    db.commit()
    return redirect(f"/farmer/listings/{listing_id}")


@router.get("/browse")
def browse(
    request: Request, db: DB, account: Account, crop: Annotated[str, Query(max_length=80)] = "",
    locality: Annotated[str, Query(max_length=100)] = "", pickup_date: Annotated[str, Query(max_length=10)] = "",
):
    require(account, "buyer")
    py_date = None
    if pickup_date:
        try:
            py_date = date.fromisoformat(pickup_date)
        except ValueError:
            raise HTTPException(422, "Enter a pickup date in YYYY-MM-DD format.") from None
        if py_date.isoformat() != pickup_date or py_date == date.max:
            raise HTTPException(422, "Enter a valid pickup date in YYYY-MM-DD format.")
    if "\0" in crop or "\0" in locality:
        raise HTTPException(422, "Enter a valid crop or locality.")
    query = buyer_listings(crop, locality, py_date).order_by(Listing.pickup_start, Listing.id)
    return page(request, "browse.html", account, listings=db.execute(query).all(),
                crop=crop, locality=locality, pickup_date=pickup_date)


@router.get("/browse/{listing_id}")
def buyer_detail(request: Request, db: DB, account: Account, listing_id: int):
    require(account, "buyer")
    listing = db.execute(buyer_listings().where(Listing.id == listing_id)).one_or_none()
    if listing is None:
        raise HTTPException(404, "Listing not found.")
    return page(request, "detail.html", account, listing=listing)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="Farmly", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.sessions = make_session_factory(settings.database_url.get_secret_value())
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    return app
