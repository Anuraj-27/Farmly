import os
import re
from datetime import UTC, datetime, timedelta
from secrets import token_hex, token_urlsafe

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.auth import passwords, token_hash
from app.config import Settings
from app.db import make_session_factory
from app.listings import KOLKATA
from app.main import create_app
from app.models import Listing, LoginSession, User
from app.seed import seed

FARMER_PASSWORD = token_urlsafe(18)
BUYER_PASSWORD = token_urlsafe(18)


@pytest.fixture(scope="module")
def app():
    database_url = os.environ.get("FARMLY_TEST_DATABASE_URL")
    if not database_url:
        pytest.fail("Set FARMLY_TEST_DATABASE_URL to a dedicated local PostgreSQL test database.")
    schema = f"test_{token_hex(8)}"
    factory = make_session_factory(database_url)
    with factory.begin() as db:
        db.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        url = make_url(database_url).update_query_dict({"options": f"-csearch_path={schema}"})
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("FARMLY_DATABASE_URL", url.render_as_string(hide_password=False))
            patch.setenv("FARMLY_COOKIE_SECURE", "false")
            patch.setenv("FARMLY_DEMO_FARMER_PASSWORD", FARMER_PASSWORD)
            patch.setenv("FARMLY_DEMO_BUYER_PASSWORD", BUYER_PASSWORD)
            settings = Settings()
            command.upgrade(Config("alembic.ini"), "head")
            seed(settings)
            seed(settings)
        application = create_app(settings)
        yield application
        application.state.sessions.kw["bind"].dispose()
    finally:
        with factory.begin() as db:
            db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        factory.kw["bind"].dispose()


def csrf(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match, response.text
    return match.group(1)


def sign_in(client, login, password):
    response = client.post("/login", data={
        "login": login, "password": password, "csrf_token": csrf(client.get("/login")),
    })
    assert response.status_code == 303
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "SameSite=lax" in response.headers["set-cookie"]


@pytest.fixture
def farmer(app):
    with TestClient(app, follow_redirects=False) as client:
        sign_in(client, "farmer@farmly.test", FARMER_PASSWORD)
        yield client


@pytest.fixture
def buyer(app):
    with TestClient(app, follow_redirects=False) as client:
        sign_in(client, "buyer@farmly.test", BUYER_PASSWORD)
        yield client


def draft(crop="Tomatoes"):
    start = (datetime.now(KOLKATA) + timedelta(days=3)).replace(hour=9, minute=0)
    end = start + timedelta(hours=2)
    return {
        "crop": crop, "locality": "Demo Nagar", "total_kg": "100", "price_rupees": "25",
        "pickup_start": start.isoformat(timespec="minutes")[:16],
        "pickup_end": end.isoformat(timespec="minutes")[:16],
        "pickup_instructions": "Private gate code 9876", "notes": "Fictional produce",
    }


def save(farmer, values):
    response = farmer.post("/farmer/listings", data={
        **values, "csrf_token": csrf(farmer.get("/farmer/listings/new")),
    })
    assert response.status_code == 303, response.text
    return response.headers["location"]


def act(farmer, path, action):
    return farmer.post(f"{path}/{action}", data={"csrf_token": csrf(farmer.get(path))})


def test_health_and_idempotent_seed(app):
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/static/farmly.css").status_code == 200
    with app.state.sessions() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 2
        for user in db.scalars(select(User)):
            assert user.password_hash.startswith("$argon2id$")


def test_farmer_and_buyer_listing_flow(farmer, buyer):
    values = draft()
    path = save(farmer, values)
    detail = f"/browse/{path.rsplit('/', 1)[1]}"
    assert "Draft" in farmer.get(path).text
    assert "Tomatoes" not in buyer.get("/browse").text.replace('placeholder="Tomatoes"', "")
    assert buyer.get(detail).status_code == 404

    editor = farmer.get(f"{path}/edit")
    assert editor.status_code == 200
    assert "Private gate code 9876" in editor.text
    for quantity in ("110", "100"):
        updated = farmer.post(f"{path}/edit", data={
            **values, "total_kg": quantity, "csrf_token": csrf(editor),
        })
        assert updated.status_code == 303
        assert f"{quantity} kg" in farmer.get(path).text
    assert act(farmer, path, "publish").status_code == 303
    assert farmer.post(f"{path}/edit", data={
        **values, "csrf_token": csrf(editor),
    }).status_code == 409

    results = buyer.get("/browse", params={
        "crop": "tomatoes", "locality": "DEMO NAGAR", "pickup_date": values["pickup_start"][:10],
    })
    assert results.status_code == 200
    assert f'href="{detail}"' in results.text
    assert "100 kg available" in results.text
    assert "₹25.00/kg" in results.text
    for filters in ({"crop": "Onions"}, {"locality": "Elsewhere"}, {"pickup_date": "2000-01-01"}):
        assert detail not in buyer.get("/browse", params=filters).text
    assert detail in buyer.get("/browse?crop=Tomatoes&locality=&pickup_date=").text
    public = buyer.get(detail)
    assert public.status_code == 200
    assert "Fictional produce" in public.text
    for response in (public, results):
        assert "Private gate code 9876" not in response.text
        assert "Private pickup instructions" not in response.text

    assert act(farmer, path, "close").status_code == 303
    assert "Closed" in farmer.get(path).text
    assert buyer.get(detail).status_code == 404
    assert detail not in buyer.get("/browse").text


def test_expired_listing_and_stale_draft(app, farmer, buyer):
    published = save(farmer, draft("Expired crop"))
    stale = save(farmer, draft("Stale draft"))
    assert act(farmer, published, "publish").status_code == 303
    ids = [int(path.rsplit("/", 1)[1]) for path in (published, stale)]
    now = datetime.now(UTC)
    with app.state.sessions.begin() as db:
        db.execute(update(Listing).where(Listing.id.in_(ids)).values(
            pickup_start=now - timedelta(days=2), pickup_end=now - timedelta(days=1),
        ))
    assert "Expired crop" not in buyer.get("/browse").text
    assert buyer.get(f"/browse/{ids[0]}").status_code == 404
    assert act(farmer, stale, "publish").status_code == 409


@pytest.mark.parametrize("invalid", [
    {"total_kg": "0"}, {"total_kg": "1.5"}, {"price_rupees": "0"}, {"price_rupees": "25.001"},
    {"pickup_start": "2000-01-01T09:00"}, {"pickup_end": "2000-01-01T11:00"},
])
def test_invalid_listing_inputs(farmer, invalid):
    response = farmer.post("/farmer/listings", data={
        **draft(), **invalid, "csrf_token": csrf(farmer.get("/farmer/listings/new")),
    })
    assert response.status_code == 422
    assert 'role="alert"' in response.text


def test_role_and_ownership(app, farmer, buyer):
    path = save(farmer, draft("Owned crop"))
    buyer_token = csrf(buyer.get("/browse"))
    assert buyer.post(f"{path}/publish", data={"csrf_token": buyer_token}).status_code == 403
    assert buyer.get(path).status_code == 403
    assert buyer.get(f"{path}/edit").status_code == 403
    second_password = token_urlsafe(18)
    with app.state.sessions.begin() as db:
        db.add(User(display_name="Second Farmer", role="farmer", login="second@farmly.test",
                    password_hash=passwords.hash(second_password)))
    with TestClient(app, follow_redirects=False) as other:
        sign_in(other, "second@farmly.test", second_password)
        assert other.get(f"{path}/edit").status_code == 404
        assert other.post(f"{path}/edit", data={
            **draft(), "csrf_token": csrf(other.get("/farmer")),
        }).status_code == 404


@pytest.mark.parametrize("bad_token", [{}, {"csrf_token": "invalid"}])
def test_all_browser_writes_require_csrf(app, farmer, bad_token):
    with TestClient(app, follow_redirects=False) as guest:
        guest.get("/login")
        assert guest.post("/login", data={
            "login": "farmer@farmly.test", "password": FARMER_PASSWORD, **bad_token,
        }).status_code == 403
    path = save(farmer, draft("CSRF crop"))
    for url in ("/farmer/listings", f"{path}/edit", f"{path}/publish", f"{path}/close", "/logout"):
        assert farmer.post(url, data={**draft(), **bad_token}).status_code == 403


def test_logout_revocation_and_session_expiry(app, farmer, buyer):
    token = farmer.cookies.get("farmly_session")
    assert farmer.post("/logout", data={"csrf_token": csrf(farmer.get("/farmer"))}).status_code == 303
    with app.state.sessions() as db:
        assert db.get(LoginSession, token_hash(token)) is None
    assert farmer.get("/farmer").headers["location"] == "/login"
    with app.state.sessions.begin() as db:
        session = db.get(LoginSession, token_hash(buyer.cookies.get("farmly_session")))
        session.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert buyer.get("/browse").headers["location"] == "/login"


@pytest.mark.parametrize("invalid", [
    {"total_kg": 0}, {"remaining_kg": -1}, {"remaining_kg": 101}, {"price_paise": 0},
    {"pickup_end": datetime(2000, 1, 1, tzinfo=UTC)},
])
def test_database_constraints(app, invalid):
    now = datetime.now(UTC)
    with app.state.sessions() as db:
        farmer_id = db.scalar(select(User.id).where(User.login == "farmer@farmly.test"))
        values = {
            "farmer_id": farmer_id, "crop": "Tomatoes", "locality": "Demo Nagar",
            "notes": "", "pickup_instructions": "Demo gate", "total_kg": 100,
            "remaining_kg": 100, "price_paise": 2500, "pickup_start": now,
            "pickup_end": now + timedelta(hours=1),
        }
        with pytest.raises(IntegrityError, match="check constraint"):
            with db.begin_nested():
                db.add(Listing(**{**values, **invalid}))
