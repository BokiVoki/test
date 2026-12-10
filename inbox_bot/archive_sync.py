"""하루앱 콘텐츠 아카이브(Supabase archive) → 옵시디언 볼트 한 방향 동기화.

하루앱(책/영화/드라마/웹툰 등 "읽고·보고 싶은 콘텐츠" 기록)이 원본이고,
여기서는 그 내용을 옵시디언 노트로 미러링만 한다(옵시디언에서 고친 건 하루앱에
다시 안 올라감 — art_sync/memo_sync와 같은 원칙).

항목 수가 많아질 수 있어서(수백 개 단위) 하나씩 커밋하면 히스토리가 지저분해지므로,
바뀐 노트만 모아 vault.write_notes_batch()로 한 커밋에 올린다.

환경변수(일정봇/그림공부와 이름을 맞췄다 — 같은 값을 인박스봇 서비스에 넣으면 됨):
  SUPABASE_URL, SUPABASE_SERVICE_KEY, HARU_OWNER_ID

종류 허브(2026-12-11): 아카이브 534개가 전부 서로 안 이어진 채 그래프에 점으로만
찍혀서 "너무 점이다"는 제보를 받고, 콘텐츠 종류(책/영화/드라마/…)별 허브(`관련: [[영화]]`)를
붙여 그 9종류를 중심으로 모이게 함 + 같은 작가/감독 작품이 2개 이상이면 그 이름으로도
한 번 더 묶음(그림공부 작가-작품 패턴과 같은 원리) — 그림공부의 `Artists/`처럼 별도 폴더를
새로 만들지 않고, 캡처봇이 이미 쓰던 `Hubs/{이름}.md` 허브 체계를 그대로 재사용해서
캡처로 저장된 다른 노트들과도 자연히 합쳐지게 함(예: 아카이브 '영화' 허브 ↔ 캡처로 저장한
영화 관련 생각 노트의 '영화' 허브가 같은 파일)."""
import os
from collections import Counter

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

# content_type → 허브 이름. graphic_book/manga는 둘 다 '만화' 하나로 합침(manga가 2건뿐이라
# 따로 허브를 만들면 거의 비어서) — 캡처봇이 이미 쓰고 있는 'Hubs/영화.md'/'Hubs/만화.md'와
# 이름이 겹치면 그 파일을 그대로 같이 씀(새로 안 만듦).
TYPE_HUB = {
    "book": "책", "graphic_book": "만화", "manga": "만화", "movie": "영화",
    "drama": "드라마", "documentary": "다큐멘터리", "article": "기사",
    "exhibition": "전시", "other": "기타",
}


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


def _hub_links_for(a: dict, author_counts: Counter) -> list:
    """이 항목이 연결될 허브 이름 목록 — 종류 허브는 항상, 작가/감독 허브는 그 이름으로
    된 작품이 2개 이상일 때만(1개뿐인 작가까지 전부 허브로 만들면 오히려 노드 수만 늘고
    서로 안 이어져서 '점 많음' 문제를 그대로 반복하게 됨)."""
    hubs = [TYPE_HUB.get(a.get("type") or "", "기타")]
    author = (a.get("author") or "").strip()
    if author and author_counts.get(author, 0) >= 2:
        hubs.append(author)
    return hubs


def _archive_note(a: dict, hub_links: list) -> str:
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
    for hub in hub_links:
        if vault.safe_hub_name(hub):
            lines.append(f"관련: [[{hub}]]")
    if hub_links:
        lines.append("")
    return "\n".join(lines)


def sync_archive() -> tuple:
    """하루앱 콘텐츠 아카이브를 옵시디언 노트로 미러링(종류·작가 허브 링크 포함).
    바뀐 노트+새 허브가 있으면 한 커밋으로 올림. 반환: (갱신한 노트 수, 새로 만든 허브 수)."""
    if not is_configured():
        raise RuntimeError(
            "아카이브 동기화 연결이 안 됐어요. Railway(인박스봇)에 "
            "SUPABASE_URL / SUPABASE_SERVICE_KEY / HARU_OWNER_ID 를 넣어주세요."
        )
    rows = _get(
        "archive",
        "id,title,type,status,rating,notes,tags,author,publisher,year_watched,date_completed,source,cover_url",
    )
    author_counts = Counter((a.get("author") or "").strip() for a in rows if (a.get("author") or "").strip())

    existing = vault.existing_shas(FOLDER)
    changed = {}
    used_hubs = set()
    for a in rows:
        hub_links = _hub_links_for(a, author_counts)
        used_hubs.update(h for h in hub_links if vault.safe_hub_name(h))
        fname = _basename(a) + ".md"
        content = _archive_note(a, hub_links)
        if existing.get(fname) != vault.blob_sha(content):
            changed[f"{FOLDER}/{fname}"] = content

    existing_hubs = vault.existing_shas("Hubs")
    new_hubs = sorted(h for h in used_hubs if f"{h}.md" not in existing_hubs)
    for h in new_hubs:
        changed[f"Hubs/{h}.md"] = vault.hub_note_content(h)

    if changed:
        vault.write_notes_batch(
            changed,
            commit_msg=f"archive sync: {len(rows)}개 점검, 허브 {len(new_hubs)}개 추가",
        )
    n_notes = len(changed) - len(new_hubs)
    return n_notes, len(new_hubs)
