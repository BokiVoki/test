"""하루앱 콘텐츠 아카이브(Supabase archive) → 옵시디언 볼트 한 방향 동기화.

하루앱(책/영화/드라마/웹툰 등 "읽고·보고 싶은 콘텐츠" 기록)이 원본이고,
여기서는 그 내용을 옵시디언 노트로 미러링만 한다(옵시디언에서 고친 건 하루앱에
다시 안 올라감 — art_sync/memo_sync와 같은 원칙).

항목 수가 많아질 수 있어서(수백 개 단위) 하나씩 커밋하면 히스토리가 지저분해지므로,
바뀐 노트만 모아 vault.write_notes_batch()로 한 커밋에 올린다.

환경변수(일정봇/그림공부와 이름을 맞췄다 — 같은 값을 인박스봇 서비스에 넣으면 됨):
  SUPABASE_URL, SUPABASE_SERVICE_KEY, HARU_OWNER_ID
"""
import os

import requests

from . import capture, vault


def _base_url(raw: str) -> str:
    u = (raw or "").strip().rstrip("/")
    for suffix in ("/rest/v1", "/rest"):
        if u.endswith(suffix):
            u = u[: -len(suffix)].rstrip("/")
    return u


SUPABASE_URL = _base_url(os.getenv("SUPABASE_URL", ""))
SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "")
OWNER_ID = os.getenv("HARU_OWNER_ID", "")

FOLDER = "Archive"

TYPE_EMOJI = {
    "book": "📚", "graphic_book": "📖", "manga": "📖", "movie": "🎬",
    "drama": "📺", "documentary": "🎞", "article": "📰", "exhibition": "🖼",
    "other": "📦",
}
STATUS_LABEL = {"not_started": "시작 전", "in_progress": "진행 중", "completed": "완료"}


def is_configured() -> bool:
    return bool(SUPABASE_URL and SERVICE_KEY and OWNER_ID) and vault.is_configured()


def _get(table: str, select: str) -> list:
    resp = requests.get(
        f"{SUPABASE_URL}/rest/v1/{table}",
        headers={"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"},
        params=[("select", select), ("owner", f"eq.{OWNER_ID}")],
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


def _tags(raw: str) -> list:
    if not raw:
        return []
    return capture._clean_tags([t.strip() for t in raw.split(",") if t.strip()])


def _suffix(id_: str) -> str:
    s = "".join(ch for ch in (id_ or "") if ch.isalnum())
    return s[-6:] if s else "000000"


def _basename(a: dict) -> str:
    title = (a.get("title") or "").strip() or "제목 없음"
    return f"{capture._slugify(title)} {_suffix(a.get('id'))}".strip()


def _archive_note(a: dict) -> str:
    emoji = TYPE_EMOJI.get(a.get("type") or "", "📦")
    tags = _tags(a.get("tags"))
    title = (a.get("title") or "").strip() or "제목 없음"
    lines = [
        "---", "type: archive", f"archive_id: {a['id']}",
        f'content_type: "{a.get("type") or ""}"',
        f'status: "{a.get("status") or ""}"',
        "tags: [" + ", ".join(tags) + "]",
    ]
    if a.get("rating"):
        lines.append(f"rating: {a['rating']}")
    lines += ["---", "", f"# {emoji} {title}", ""]
    if a.get("cover_url"):
        lines.append(f"![]({a['cover_url']})")
        lines.append("")
    meta = []
    if a.get("author"):
        meta.append(f"- 작가/감독: {a['author']}")
    if a.get("publisher"):
        meta.append(f"- 출판사: {a['publisher']}")
    if a.get("year_watched"):
        meta.append(f"- 연도: {a['year_watched']}")
    if a.get("status"):
        meta.append(f"- 상태: {STATUS_LABEL.get(a['status'], a['status'])}")
    if a.get("date_completed"):
        meta.append(f"- 완료일: {a['date_completed']}")
    if a.get("source"):
        meta.append(f"- 출처: {a['source']}")
    if meta:
        lines += meta
        lines.append("")
    notes = (a.get("notes") or "").strip()
    if notes:
        lines += ["## 메모", notes, ""]
    return "\n".join(lines)


def sync_archive() -> int:
    """하루앱 콘텐츠 아카이브를 옵시디언 노트로 미러링. 바뀐 노트가 있으면 한 커밋으로 올림.
    반환: 이번에 갱신한 노트 수."""
    if not is_configured():
        raise RuntimeError(
            "아카이브 동기화 연결이 안 됐어요. Railway(인박스봇)에 "
            "SUPABASE_URL / SUPABASE_SERVICE_KEY / HARU_OWNER_ID 를 넣어주세요."
        )
    rows = _get(
        "archive",
        "id,title,type,status,rating,notes,tags,author,publisher,year_watched,date_completed,source,cover_url",
    )
    existing = vault.existing_shas(FOLDER)

    changed = {}
    for a in rows:
        fname = _basename(a) + ".md"
        content = _archive_note(a)
        if existing.get(fname) != vault.blob_sha(content):
            changed[f"{FOLDER}/{fname}"] = content

    if changed:
        vault.write_notes_batch(changed, commit_msg=f"archive sync: {len(changed)}개")
    return len(changed)
