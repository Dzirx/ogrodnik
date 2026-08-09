import boto3
from botocore.client import Config

from app.config import settings


def get_client():
    return boto3.client(
        "s3",
        endpoint_url=settings.minio_endpoint,
        aws_access_key_id=settings.minio_access_key,
        aws_secret_access_key=settings.minio_secret_key,
        config=Config(signature_version="s3v4"),
    )


def ensure_bucket() -> None:
    client = get_client()
    existing = {b["Name"] for b in client.list_buckets().get("Buckets", [])}
    if settings.minio_bucket not in existing:
        client.create_bucket(Bucket=settings.minio_bucket)


def upload_bytes(object_key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    client = get_client()
    client.put_object(
        Bucket=settings.minio_bucket, Key=object_key, Body=data, ContentType=content_type
    )
    return object_key


def download_bytes(object_key: str) -> bytes:
    client = get_client()
    response = client.get_object(Bucket=settings.minio_bucket, Key=object_key)
    return response["Body"].read()
