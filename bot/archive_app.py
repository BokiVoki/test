"""일정 비서봇의 아카이브(책/웹툰/영화 등) → 하루앱 Supabase `archive` 표로 거울복사.

봇의 Archive 시트(Google Sheets)는 그대로 원본으로 남고, 여기서는 같은 내용을
Supabase `archive` 테이블에도 매번 같이 써서(add/update/delete) 하루앱 웹앱에서
바로 보고 고칠 수 있게 한다. 실패해도 봇의 시트 기능 자체는 안 깨지게
(mirror는 best-effort) 오류 종류만 로그에 남긴다. 수동 복사는 기존 값을 유지한다.

환경변수는 haru_app.py 와 동일한 것을 공유(SUPABASE_URL/SUPABASE_SERVICE_KEY/HARU_OWNER_ID).
"""
import os
import logging

import requests

from .models import ContentEntry


def _base_url(raw: str) -> str:
    u = (raw or "").strip().rstrip("/")
    for suffix in ("/rest/v1", "/rest"):
        if u.endswith(suffix):
            u = u[: -len(suffix)].rstrip("/")
    return u


SUPABASE_URL = _base_url(os.getenv("SUPABASE_URL", ""))
SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "")
OWNER_ID = os.getenv("HARU_OWNER_ID", "")


def is_configured() -> bool:
    return bool(SUPABASE_URL and SERVICE_KEY and OWNER_ID)


def _headers(upsert: bool = False) -> dict:
    h = {
        "apikey": SERVICE_KEY,
        "Authorization": f"Bearer {SERVICE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }
    if upsert:
        h["Prefer"] = "resolution=merge-duplicates,return=minimal"
    return h


def _row(entry: ContentEntry) -> dict:
    return {
        "id": entry.id,
        "owner": OWNER_ID,
        "title": entry.title,
        "type": entry.type,
        "status": entry.status,
        "progress": entry.progress,
        "rating": entry.rating,
        "notes": entry.notes,
        "tags": entry.tags,
        "date_added": entry.date_added,
        "date_updated": entry.date_updated,
        "date_completed": entry.date_completed,
        "source": entry.source,
        "raw_log": entry.raw_log,
        "author": entry.author,
        "year_watched": entry.year_watched,
        "publisher": entry.publisher,
    }


logger = logging.getLogger(__name__)


def _write(method, **kwargs) -> bool:
    try:
        result = method(f"{SUPABASE_URL}/rest/v1/archive", timeout=20, **kwargs)
        result.raise_for_status()
        if 200 <= result.status_code < 300:
            return True
        logger.warning("아카이브 복사 응답 확인 필요 (%s)", result.status_code)
    except requests.RequestException as exc:
        logger.warning("아카이브 복사 실패 (%s)", type(exc).__name__)
    return False


def upsert_entry(entry: ContentEntry) -> bool:
    return batch_upsert([entry])


def batch_upsert(entries: list[ContentEntry], *, missing_only=False) -> bool:
    """일상 편집은 갱신하고, 수동 일괄 가져오기는 이미 있는 ID를 건너뛴다."""
    if not entries:
        return True
    if not is_configured() or any(not e.id for e in entries):
        logger.warning("아카이브 연결 또는 ID 누락으로 복사 보류")
        return False
    headers = _headers(upsert=True)
    if missing_only:
        headers["Prefer"] = "resolution=ignore-duplicates,return=minimal"
    return _write(requests.post, headers=headers, params={"on_conflict": "id"},
                  json=[_row(e) for e in entries])


def delete_entry(entry_id: str) -> bool:
    if not is_configured() or not entry_id:
        return False
    return _write(requests.delete, headers=_headers(),
                  params={"id": f"eq.{entry_id}", "owner": f"eq.{OWNER_ID}"})
