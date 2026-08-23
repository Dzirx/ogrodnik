from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://ogrodnik:ogrodnik@localhost:5432/ogrodnik"
    redis_url: str = "redis://localhost:6379/0"

    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "source_blocks"

    minio_endpoint: str = "http://localhost:9000"
    minio_access_key: str = "ogrodnik"
    minio_secret_key: str = "ogrodnik12345"
    minio_bucket: str = "ogrodnik-sources"

    openai_api_key: str = "changeme"
    embedding_model: str = "text-embedding-3-large"

    auth_username: str = "redaktor"
    auth_password: str = "changeme"

    # Uzywany do budowania bezwzglednych linkow do zrodel w PDF-ie (patrz
    # app/generation/render.py::_evidence_source_info) - PDF jest plikiem
    # otwieranym poza sesja przegladarki, wiec link do strony zrodlowej musi
    # zawierac pelna domene, nie sama sciezke.
    public_base_url: str = "http://localhost:8000"


settings = Settings()
