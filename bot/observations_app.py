"""일정 비서봇 "관찰 ..." 메시지 → 하루앱 관찰일지(Supabase `observations` 표)로 바로 저장.

하루앱 관찰일지 탭과 완전히 같은 스키마(단일 `content` 칸, 2026-12-08에 상태/감정/행동
3칸에서 하나로 단순화됨)를 그대로 씀 — 환경변수도 haru_app.py 와 완전히 동일한 것을
공유(SUPABASE_URL/SUPABASE_SERVICE_KEY/HARU_OWNER_ID, 이미 Railway에 있어서 새로 넣을 것 없음).
"""
import os
import uuid
from datetime import datetime, timezone

import requests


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


def add_observation(content: str) -> None:
    """관찰 기록 하나를 observations 표에 저장한다. 실패하면 예외를 던진다(호출부에서 안내)."""
    if not is_configured():
        raise RuntimeError(
            "하루앱 연결이 안 됐어요. Railway에 SUPABASE_URL / "
            "SUPABASE_SERVICE_KEY / HARU_OWNER_ID 를 넣어주세요."
        )
    content = (content or "").strip()
    if not content:
        raise ValueError("빈 내용은 넣을 수 없어요.")

    row = {
        "id": str(uuid.uuid4()),
        "owner": OWNER_ID,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "content": content,
    }
    resp = requests.post(
        f"{SUPABASE_URL}/rest/v1/observations",
        headers={
            "apikey": SERVICE_KEY,
            "Authorization": f"Bearer {SERVICE_KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        },
        json=row,
        timeout=15,
    )
    if resp.status_code >= 300:
        raise RuntimeError(f"관찰일지 저장 실패 ({resp.status_code}): {resp.text[:200]}")
