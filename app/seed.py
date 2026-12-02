from getpass import getpass

from sqlalchemy.dialects.postgresql import insert

from app.auth import passwords
from app.config import Settings
from app.db import make_session_factory
from app.models import User


def seed(settings: Settings) -> None:
    accounts = [
        ("farmer", "Demo Farmer", settings.demo_farmer_password),
        ("buyer", "Demo Buyer", settings.demo_buyer_password),
    ]
    factory = make_session_factory(settings.database_url.get_secret_value())
    with factory.begin() as db:
        for role, name, configured in accounts:
            password = configured.get_secret_value() if configured else ""
            password = password or getpass(f"Password for {role}@farmly.test: ")
            if not 12 <= len(password) <= 256:
                raise SystemExit("Demo passwords must be 12–256 characters.")
            db.execute(insert(User).values(
                role=role,
                display_name=name,
                login=f"{role}@farmly.test",
                password_hash=passwords.hash(password),
            ).on_conflict_do_nothing(index_elements=[User.login]))


if __name__ == "__main__":
    seed(Settings())
    print("Demo accounts are ready.")
