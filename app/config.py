from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="FARMLY_")

    database_url: SecretStr
    cookie_secure: bool = False
    demo_farmer_password: SecretStr | None = None
    demo_buyer_password: SecretStr | None = None
