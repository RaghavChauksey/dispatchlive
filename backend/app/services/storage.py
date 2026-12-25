"""S3 pre-signed URL generator (works with AWS S3, LocalStack, or local mock)."""
import re
import uuid
from app.config import get_settings

try:
    import boto3  # type: ignore
except Exception:
    boto3 = None


def generate_pod_upload_url(org_id: str, order_id: str, filename: str, content_type: str = "image/jpeg") -> dict:
    settings = get_settings()
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", filename)[:80]
    s3_key = f"pod/{org_id}/{order_id}/{uuid.uuid4().hex}_{safe_name}"

    if boto3 is not None and settings.app_env != "test":
        try:
            client_kwargs: dict = {"region_name": settings.s3_region}
            if settings.s3_endpoint_url:
                client_kwargs["endpoint_url"] = settings.s3_endpoint_url
            client = boto3.client("s3", **client_kwargs)
            url = client.generate_presigned_url(
                ClientMethod="put_object",
                Params={"Bucket": settings.s3_bucket, "Key": s3_key, "ContentType": content_type},
                ExpiresIn=300,
            )
            return {"upload_url": url, "s3_key": s3_key, "expires_in": 300}
        except Exception:
            pass

    mock_base = settings.s3_endpoint_url or f"https://{settings.s3_bucket}.s3.{settings.s3_region}.amazonaws.com"
    return {
        "upload_url": f"{mock_base}/{s3_key}?X-Amz-Expires=300&mock=true",
        "s3_key": s3_key,
        "expires_in": 300,
    }
