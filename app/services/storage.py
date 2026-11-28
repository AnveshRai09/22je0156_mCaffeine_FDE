"""PDF storage in Supabase Storage (private bucket), via its REST API.

The bucket is private: the browser never gets a permanent link, only a signed URL
that expires after SIGNED_URL_SECONDS, minted after the permission check.
"""
import logging
import os
import re
import uuid

import httpx
from fastapi import HTTPException

log = logging.getLogger("po-tool.storage")
SIGNED_URL_SECONDS = 600


def _cfg():
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_KEY", "")
    bucket = os.getenv("SUPABASE_BUCKET", "pep-purchase-order-pdfs")
    if not url or not key:
        log.error("Storage not configured: SUPABASE_URL / SUPABASE_SERVICE_KEY missing")
        raise HTTPException(status_code=503, detail="File storage is not available right now. Please try again later.")
    return url, key, bucket


def _headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}", "apikey": key}


def make_key(filename: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "po.pdf")[-80:]
    return f"pos/{uuid.uuid4().hex}/{safe}"


def upload_pdf(key: str, data: bytes) -> None:
    url, skey, bucket = _cfg()
    try:
        r = httpx.post(f"{url}/storage/v1/object/{bucket}/{key}", content=data,
                       headers={**_headers(skey), "Content-Type": "application/pdf", "x-upsert": "false"},
                       timeout=30)
    except httpx.HTTPError as exc:
        log.error("Storage upload failed (network) key=%s: %s", key, exc)
        raise HTTPException(status_code=503, detail="Couldn't save the PDF right now. Please try again.")
    if r.status_code >= 300:
        log.error("Storage upload failed key=%s status=%s body=%s", key, r.status_code, r.text[:300])
        raise HTTPException(status_code=503, detail="Couldn't save the PDF right now. Please try again.")
    log.info("Stored PDF %s (%d bytes)", key, len(data))


def delete_pdf(key: str) -> None:
    try:
        url, skey, bucket = _cfg()
        httpx.request("DELETE", f"{url}/storage/v1/object/{bucket}", json={"prefixes": [key]},
                      headers=_headers(skey), timeout=15)
    except Exception as exc:  # noqa: BLE001 — best effort cleanup
        log.warning("Could not delete orphan PDF %s: %s", key, exc)


def signed_url(key: str) -> str:
    url, skey, bucket = _cfg()
    try:
        r = httpx.post(f"{url}/storage/v1/object/sign/{bucket}/{key}",
                       json={"expiresIn": SIGNED_URL_SECONDS}, headers=_headers(skey), timeout=15)
    except httpx.HTTPError as exc:
        log.error("Signed URL failed (network) key=%s: %s", key, exc)
        raise HTTPException(status_code=503, detail="Couldn't open the PDF right now. Please try again.")
    if r.status_code >= 300:
        log.error("Signed URL failed key=%s status=%s body=%s", key, r.status_code, r.text[:300])
        raise HTTPException(status_code=503, detail="Couldn't open the PDF right now. Please try again.")
    path = r.json().get("signedURL") or r.json().get("signedUrl")
    return f"{url}/storage/v1{path}"
