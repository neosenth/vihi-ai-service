"""S3 presigned upload operations aligned with video-service style."""

from __future__ import annotations

import math
import os
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import boto3

from app.config import Config

# Disallow path traversal, separators, and control chars in filenames
_FILENAME_UNSAFE = re.compile(r"\.\.|[\x00-\x1f\\/]")


def _sanitize_filename(filename: str) -> str:
    """Extract safe extension from filename. Rejects path traversal and control chars."""
    if not filename or _FILENAME_UNSAFE.search(filename):
        return ".mp4"
    ext = os.path.splitext(filename)[1]
    return ext if ext and len(ext) <= 10 else ".mp4"


class StorageService:
    def __init__(self, cfg: Config):
        self._cfg = cfg
        self._s3 = boto3.client(
            "s3",
            endpoint_url=cfg.s3.endpoint or None,
            region_name=cfg.s3.region,
            aws_access_key_id=cfg.s3.access_key_id,
            aws_secret_access_key=cfg.s3.secret_access_key,
        )

    def initiate_upload(self, user_id: str, job_type: str, filename: str, content_type: str, file_size: int) -> dict:
        ext = _sanitize_filename(filename)
        analysis_id = str(uuid4())
        type_segment = job_type.replace("_", "-")
        s3_key = f"ai/post-media/{type_segment}/{user_id}/{analysis_id}/source/original{ext}"
        expires = self._cfg.s3.upload_expiry_seconds
        expires_at = int((datetime.now(timezone.utc) + timedelta(seconds=expires)).timestamp())

        if file_size > self._cfg.s3.multipart_size:
            mp = self._s3.create_multipart_upload(
                Bucket=self._cfg.s3.media_bucket,
                Key=s3_key,
                ContentType=content_type,
            )
            upload_id = mp["UploadId"]
            part_size = self._cfg.s3.multipart_size
            num_parts = int(math.ceil(file_size / part_size))
            parts = []
            for i in range(num_parts):
                part_number = i + 1
                url = self._s3.generate_presigned_url(
                    "upload_part",
                    Params={
                        "Bucket": self._cfg.s3.media_bucket,
                        "Key": s3_key,
                        "UploadId": upload_id,
                        "PartNumber": part_number,
                    },
                    ExpiresIn=expires,
                )
                start = i * part_size
                end = min((i + 1) * part_size - 1, file_size - 1)
                parts.append(
                    {
                        "part_number": part_number,
                        "upload_url": url,
                        "start_byte": start,
                        "end_byte": end,
                    }
                )
            return {
                "upload_session_id": str(uuid4()),
                "is_multipart": True,
                "upload_id": upload_id,
                "parts": parts,
                "headers": {"Content-Type": content_type},
                "expires_at": expires_at,
                "s3_bucket": self._cfg.s3.media_bucket,
                "s3_key": s3_key,
                "upload_url": "",
            }

        url = self._s3.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self._cfg.s3.media_bucket,
                "Key": s3_key,
                "ContentType": content_type,
            },
            ExpiresIn=expires,
        )
        return {
            "upload_session_id": str(uuid4()),
            "is_multipart": False,
            "upload_id": "",
            "parts": [],
            "headers": {"Content-Type": content_type},
            "expires_at": expires_at,
            "s3_bucket": self._cfg.s3.media_bucket,
            "s3_key": s3_key,
            "upload_url": url,
        }

    def complete_multipart(self, bucket: str, key: str, upload_id: str, parts: list[dict]) -> None:
        completed = [{"PartNumber": int(p["part_number"]), "ETag": p["etag"]} for p in parts]
        self._s3.complete_multipart_upload(
            Bucket=bucket,
            Key=key,
            UploadId=upload_id,
            MultipartUpload={"Parts": completed},
        )

    def head_object(self, bucket: str, key: str) -> None:
        self._s3.head_object(Bucket=bucket, Key=key)

    def head_object_info(self, bucket: str, key: str) -> dict:
        return self._s3.head_object(Bucket=bucket, Key=key)

    def post_analysis_archive_location(self, *, user_id: str, job_id: str, job_type: str, filename: str) -> dict:
        ext = _sanitize_filename(filename)
        type_segment = job_type.replace("_", "-")
        return {
            "s3_bucket": self._cfg.s3.media_bucket,
            "s3_key": f"ai/post-media/{type_segment}/{user_id}/{job_id}/source/preview{ext}",
        }

    def put_post_analysis_archive(
        self,
        *,
        user_id: str,
        job_id: str,
        job_type: str,
        filename: str,
        content_type: str,
        media: bytes,
    ) -> dict:
        location = self.post_analysis_archive_location(
            user_id=user_id,
            job_id=job_id,
            job_type=job_type,
            filename=filename,
        )
        resp = self._s3.put_object(
            Bucket=location["s3_bucket"],
            Key=location["s3_key"],
            Body=media,
            ContentType=content_type,
        )
        return {
            "s3_bucket": location["s3_bucket"],
            "s3_key": location["s3_key"],
            "etag": str(resp.get("ETag") or "").strip('"'),
        }
