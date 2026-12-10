"""하루앱 메모(Supabase memos) → 옵시디언 볼트 한 방향 동기화.

하루앱(Supabase memos)이 원본이고, 여기서는 그 내용을 옵시디언 노트로
미러링만 한다(옵시디언에서 고친 건 하루앱에 다시 안 올라감 — art_sync와 같은 원칙).
메모 본문은 하루앱 전용 마커 텍스트(☐/☑ 체크박스, • 불릿, ▸/▾ 토글, 사진 마커)라서
그대로 옮기면 안 읽히므로, 옵시디언이 바로 읽을 수 있는 형태로 변환해서 적는다:
  - ☐/☑ → - [ ] / - [x] (표준 할일 체크박스)
  - •   → - (표준 불릿)
  - ▸/▾ 토글 → > [!note]-/+ 제목 (옵시디언 콜아웃, 접힌/펼친 상태까지 그대로 옮김)
  - 사진 마커 → ![](url) (memos.images가 그림공부와 같은 public 버킷이라 그대로 임베드됨)
  - 본문 속 [@제목] 멘션 중 '다른 메모'를 가리키는 것은 [[제목]] 위키링크로 바꿔서,
    옵시디언 그래프에서도 메모끼리 실제로 연결되어 보이게 함(이게 이번 기능의 핵심 포인트).
    프로젝트/할일 멘션은 옵시디언에 대응하는 노트가 없어서 굵은 글씨로만 남김.

폴더 허브(2026-12-11): 멘션은 실제론 65개 중 몇 개뿐이라(대부분 메모가 서로 멘션
안 함) 메모끼리도 그래프에서 거의 다 점으로 떨어져 보인다는 제보를 받고, 메모의
`folder`(하루앱 메모 탭의 업무/개인 분류)를 `관련: [[업무]]`/`관련: [[개인]]` 허브
링크로도 묶음 — 아카이브와 같은 `Hubs/` 허브 체계를 그대로 재사용(캡처봇이 이미
만든 허브와 이름이 겹치면 그 파일을 같이 씀). 폴더가 비어있으면 '미분류' 허브로 묶음.

노트가 많아서(메모 수십~수백 개) 하나씩 write_note()로 올리면 파일마다 커밋이
하나씩 생기므로(art_sync 패턴), 바뀐 노트들만 모아 vault.write_notes_batch()로
한 커밋에 올린다 — 바뀐 게 없으면 아무 커밋도 안 함(blob_sha 로컬 비교).

환경변수(일정봇/그림공부와 이름을 맞췄다 — 같은 값을 인박스봇 서비스에 넣으면 됨):
  SUPABASE_URL, SUPABASE_SERVICE_KEY, HARU_OWNER_ID
"""
import os
import re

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

FOLDER = "HaruMemos"
MEMO_IMG_MARKER = "📷 사진 ✕"
MEMO_IMG_MARKER_OLD = "📷 사진"
UNDERLINE_CH = "̲"
_TOGGLE_RE = re.compile(r"^(\s*)([▸▾])(\s+)(.*)$")
_CHECK_RE = re.compile(r"^(\s*)([☐☑])\s+(.*)$")
_BULLET_RE = re.compile(r"^(\s*)•\s+(.*)$")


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


def _strip_underline(s: str) -> str:
    return (s or "").replace(UNDERLINE_CH, "")


def _line_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _convert_line(line: str) -> str:
    m = _CHECK_RE.match(line)
    if m:
        box = "- [x] " if m.group(2) == "☑" else "- [ ] "
        return m.group(1) + box + _strip_underline(m.group(3))
    m = _BULLET_RE.match(line)
    if m:
        return m.group(1) + "- " + _strip_underline(m.group(2))
    return _strip_underline(line)


def _qpre(depth: int) -> str:
    return "> " * depth if depth else ""


def _convert_range(lines: list, start: int, end: int, depth: int, images: list, img_idx: list) -> list:
    out = []
    i = start
    while i < end:
        line = lines[i]
        stripped = line.strip()
        if stripped in (MEMO_IMG_MARKER, MEMO_IMG_MARKER_OLD):
            if img_idx[0] < len(images) and images[img_idx[0]]:
                out.append(_qpre(depth) + f"![]({images[img_idx[0]]})")
            img_idx[0] += 1
            i += 1
            continue
        tg = _TOGGLE_RE.match(line)
        if tg:
            indent = len(tg.group(1))
            collapsed = tg.group(2) == "▸"
            header = _strip_underline(tg.group(4))
            j = i + 1
            while j < end:
                if lines[j].strip() == "":
                    k = j
                    while k < end and lines[k].strip() == "":
                        k += 1
                    if k < end and _line_indent(lines[k]) > indent:
                        j = k
                        continue
                    break
                if _line_indent(lines[j]) > indent:
                    j += 1
                    continue
                break
            new_depth = depth + 1
            fold = "-" if collapsed else "+"
            out.append(_qpre(new_depth) + f"[!note]{fold} {header}")
            # 자식 줄의 들여쓰기(toggle indent+2)는 순전히 트리 깊이 표시용이라(실제 저장 형식이
            # depth*2 spaces로 재구성하는 것과 같은 원리) 재귀 전에 벗겨내야 함 — 안 벗기면
            # 내용 줄에 불필요한 공백이 그대로 남고, 중첩 토글 판정도 엉킴.
            strip_n = indent + 2
            child_lines = [ln[strip_n:] if len(ln) >= strip_n else "" for ln in lines[i + 1 : j]]
            out.extend(_convert_range(child_lines, 0, len(child_lines), new_depth, images, img_idx))
            i = j
            continue
        k2 = i + 1
        while k2 < end and lines[k2].strip() not in (MEMO_IMG_MARKER, MEMO_IMG_MARKER_OLD) and not _TOGGLE_RE.match(lines[k2]):
            k2 += 1
        pre = _qpre(depth)
        for idx in range(i, k2):
            conv = _convert_line(lines[idx])
            out.append(pre + conv if conv else pre.rstrip())
        i = k2
    return out


def _apply_mentions(body: str, mentions: list, titles_by_id: dict) -> str:
    for m in mentions or []:
        label = (m.get("label") or "").strip()
        if not label:
            continue
        bracket = f"[@{label}]"
        if bracket not in body:
            continue
        if m.get("kind") == "memo":
            target = titles_by_id.get(m.get("id"))
            repl = f"[[{target}]]" if target else f"**{label}**"
        else:
            repl = f"**{label}**"
        body = body.replace(bracket, repl)
    return body


def _memo_body_md(m: dict, titles_by_id: dict) -> str:
    body = _apply_mentions(m.get("body") or "", m.get("mentions") or [], titles_by_id)
    lines = body.split("\n")
    images = m.get("images") or []
    out = _convert_range(lines, 0, len(lines), 0, images, [0])
    return "\n".join(out)


def _basename(m: dict) -> str:
    title = (m.get("title") or "").strip() or "제목 없음"
    suffix = "".join(ch for ch in (m.get("id") or "") if ch.isalnum())[-6:]
    return f"{capture._slugify(title)} {suffix}".strip()


def _folder_hub(m: dict) -> str:
    return (m.get("folder") or "").strip() or "미분류"


def _memo_note(m: dict, basenames_by_id: dict) -> str:
    folder = (m.get("folder") or "").strip()
    lines = [
        "---", "type: memo", f"memo_id: {m['id']}",
        f'folder: "{folder}"', f"pinned: {'true' if m.get('pinned') else 'false'}",
        "---", "", f"# {(m.get('title') or '').strip() or '제목 없음'}", "",
    ]
    if m.get("linkmemo") and basenames_by_id.get(m["linkmemo"]):
        lines.append(f"🔗 연결: [[{basenames_by_id[m['linkmemo']]}]]")
        lines.append("")
    if m.get("linkproject"):
        lines.append(f"📁 프로젝트: {m['linkproject']}")
        lines.append("")
    lines.append(_memo_body_md(m, basenames_by_id))
    lines.append("")
    hub = _folder_hub(m)
    if vault.safe_hub_name(hub):
        lines.append(f"관련: [[{hub}]]")
        lines.append("")
    return "\n".join(lines)


def sync_memos() -> tuple:
    """하루앱 메모를 옵시디언 노트로 미러링(폴더 허브 링크 포함).
    바뀐 노트+새 허브가 있으면 한 커밋으로 올림. 반환: (갱신한 노트 수, 새로 만든 허브 수)."""
    if not is_configured():
        raise RuntimeError(
            "메모 동기화 연결이 안 됐어요. Railway(인박스봇)에 "
            "SUPABASE_URL / SUPABASE_SERVICE_KEY / HARU_OWNER_ID 를 넣어주세요."
        )
    memos = _get("memos", "id,folder,title,body,images,pinned,linkmemo,linkproject,mentions")
    basenames_by_id = {m["id"]: _basename(m) for m in memos}
    existing = vault.existing_shas(FOLDER)

    changed = {}
    used_hubs = set()
    for m in memos:
        hub = _folder_hub(m)
        if vault.safe_hub_name(hub):
            used_hubs.add(hub)
        fname = _basename(m) + ".md"
        content = _memo_note(m, basenames_by_id)
        if existing.get(fname) != vault.blob_sha(content):
            changed[f"{FOLDER}/{fname}"] = content

    existing_hubs = vault.existing_shas("Hubs")
    new_hubs = sorted(h for h in used_hubs if f"{h}.md" not in existing_hubs)
    for h in new_hubs:
        changed[f"Hubs/{h}.md"] = vault.hub_note_content(h)

    if changed:
        vault.write_notes_batch(
            changed,
            commit_msg=f"memo sync: {len(memos)}개 점검, 허브 {len(new_hubs)}개 추가",
        )
    n_notes = len(changed) - len(new_hubs)
    return n_notes, len(new_hubs)
