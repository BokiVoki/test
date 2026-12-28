"""
옵시디언 볼트 = GitHub 저장소.
봇이 만든 마크다운 노트를 GitHub Contents API로 커밋한다.

환경변수:
- GITHUB_TOKEN : 볼트 저장소에 쓰기 권한이 있는 Personal Access Token
- VAULT_REPO   : "owner/repo" 형식 (예: "BokiVoki/obsidian-vault")
- VAULT_BRANCH : 기본 "main"
"""
import base64
import hashlib
import logging
import os
import re
import time

import requests

logger = logging.getLogger(__name__)

_API = "https://api.github.com"


def is_configured() -> bool:
    return bool(os.getenv("GITHUB_TOKEN") and os.getenv("VAULT_REPO"))


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {os.getenv('GITHUB_TOKEN')}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _repo() -> str:
    return os.getenv("VAULT_REPO", "")


def _branch() -> str:
    return os.getenv("VAULT_BRANCH", "main")


def write_note(path: str, content: str, commit_msg: str = "") -> str:
    """
    볼트 저장소에 마크다운 파일을 생성/갱신한다.
    같은 path가 이미 있으면 덮어쓴다 (sha 조회 후 업데이트).
    반환: 저장된 파일의 GitHub 웹 URL
    """
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{path}"

    # 기존 파일 sha 확인 (있으면 업데이트, 없으면 생성)
    sha = None
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=15)
        if r.status_code == 200:
            sha = r.json().get("sha")
    except Exception as e:
        logger.warning(f"sha 조회 실패(무시): {e}")

    body = {
        "message": commit_msg or f"inbox: {path}",
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if sha:
        body["sha"] = sha

    resp = requests.put(url, headers=_headers(), json=body, timeout=20)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"GitHub 저장 실패 ({resp.status_code}): {resp.text[:300]}")
    return resp.json().get("content", {}).get("html_url", "")


def write_binary(path: str, data: bytes, commit_msg: str = "") -> str:
    """볼트 저장소에 바이너리 파일(이미지 등)을 커밋한다."""
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{path}"

    sha = None
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=15)
        if r.status_code == 200:
            sha = r.json().get("sha")
    except Exception:
        pass

    body = {
        "message": commit_msg or f"inbox: {path}",
        "content": base64.b64encode(data).decode("ascii"),
        "branch": branch,
    }
    if sha:
        body["sha"] = sha

    resp = requests.put(url, headers=_headers(), json=body, timeout=30)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"이미지 저장 실패 ({resp.status_code}): {resp.text[:200]}")
    return resp.json().get("content", {}).get("html_url", "")


def delete_note(path: str, commit_msg: str = "") -> bool:
    """볼트에서 파일 삭제 (위시리스트로 이동할 때 원본 인박스 노트 제거용)."""
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{path}"
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=15)
        if r.status_code != 200:
            return False
        sha = r.json().get("sha")
        resp = requests.delete(
            url, headers=_headers(),
            json={"message": commit_msg or f"remove {path}", "sha": sha, "branch": branch},
            timeout=20,
        )
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"노트 삭제 실패: {e}")
        return False


def read_note(path: str) -> str | None:
    """볼트 파일 내용을 텍스트로 읽는다. 실패 시 None."""
    import base64
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{path}"
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=15)
        if r.status_code != 200:
            return None
        return base64.b64decode(r.json().get("content", "")).decode("utf-8", errors="replace")
    except Exception as e:
        logger.warning(f"노트 읽기 실패: {e}")
        return None


def read_binary(path: str) -> bytes | None:
    """볼트의 바이너리 파일(이미지 등)을 바이트로 읽는다. 실패 시 None."""
    import base64
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{path}"
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=20)
        if r.status_code != 200:
            return None
        c = r.json().get("content", "")
        if c:
            return base64.b64decode(c)
        # 큰 파일은 download_url로
        dl = r.json().get("download_url")
        if dl:
            rr = requests.get(dl, timeout=20)
            if rr.status_code == 200:
                return rr.content
    except Exception as e:
        logger.warning(f"바이너리 읽기 실패: {e}")
    return None


def list_folder(folder: str, prefix: str = "") -> list[str]:
    """폴더의 .md 파일명 목록. prefix로 필터 (파일명에 포함되면 매칭)."""
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{folder}"
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=15)
        if r.status_code != 200:
            return []
        names = [item["name"] for item in r.json()
                 if item.get("type") == "file" and item["name"].endswith(".md")]
    except Exception as e:
        logger.warning(f"{folder} 목록 조회 실패: {e}")
        return []
    if prefix:
        needle = prefix.lower()
        names = [n for n in names if needle in n.lower()]
    return sorted(names, key=_recency_key, reverse=True)  # 최신순 (날짜가 파일명 뒤로 가도 유지)


def list_dir(path: str) -> list[dict]:
    """path 바로 안의 파일+폴더 raw 목록(GitHub API item dict 그대로, 'name'/'type' 등). 실패 시 []."""
    repo = _repo()
    branch = _branch()
    url = f"{_API}/repos/{repo}/contents/{path}"
    try:
        r = requests.get(url, headers=_headers(), params={"ref": branch}, timeout=15)
        if r.status_code != 200:
            return []
        data = r.json()
        return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"{path} 목록 조회 실패: {e}")
        return []


def _recency_key(name: str) -> str:
    """파일명에서 날짜를 뽑아 최신순 정렬용 키(YYYYMMDDHHMM). 새/옛 형식 모두 지원."""
    m = re.search(r"(\d{6})-(\d{4})\.md$", name)              # 새: 제목 260708-1359.md
    if m:
        return "20" + m.group(1) + m.group(2)
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})_(\d{4})", name)    # 옛: 2026-07-08_1359_...
    if m:
        return "".join(m.groups())
    return "0" + name                                         # 날짜 없으면 뒤로


def list_inbox(prefix: str = "") -> list[str]:
    """Inbox 폴더의 파일명 목록. prefix로 필터."""
    return list_folder("Inbox", prefix)


# ── 대량 미러링용 배치 커밋(메모·아카이브처럼 노트 수가 많은 동기화에 사용) ──
# 노트 하나씩 write_note()로 올리면 파일마다 커밋이 하나씩 생겨서(아트싱크 패턴)
# 수백 개 단위에서는 커밋 히스토리가 지저분해지고 요청 수도 2배가 됨.
# Git Data API(blob→tree→commit→ref)로 바뀐 파일 전부를 한 커밋에 모아 올린다.

def blob_sha(content: str) -> str:
    """git blob sha1을 로컬에서 계산 — 서버에 내용을 안 올려도 이미 같은지 비교 가능.
    existing_shas()가 돌려주는 GitHub 트리의 sha와 그대로 비교하면 됨."""
    data = content.encode("utf-8")
    header = f"blob {len(data)}\0".encode("utf-8")
    return hashlib.sha1(header + data).hexdigest()


_HUB_BAD_CHARS = '\\/:*?"<>|'


def safe_hub_name(hub: str) -> bool:
    """파일명으로 못 쓰는 문자가 섞인 허브 이름은 거름(캡처봇 _ensure_hub_notes와 같은 기준)."""
    return bool(hub) and not any(c in hub for c in _HUB_BAD_CHARS)


def hub_note_content(hub: str) -> str:
    """허브 노트 본문 — 캡처봇(main.py _ensure_hub_notes)이 만드는 것과 완전히 같은 형식.
    메모/아카이브 동기화도 이 템플릿을 그대로 써서 같은 이름이면 같은 Hubs/ 파일을 공유하게 함
    (예: 아카이브의 '영화' 허브가 캡처봇이 이미 만들어둔 Hubs/영화.md와 자연히 합쳐짐)."""
    return (f"---\ntype: hub\ntags: [허브]\n---\n\n# {hub}\n\n"
            f"_이 주제로 묶인 노트들의 허브._\n")


def existing_shas(folder: str) -> dict:
    """그 폴더 바로 아래 .md 파일들의 {파일명: blob sha}. list_dir() 재사용 —
    각 항목의 'sha'가 이미 git blob sha라 내용을 따로 안 받아와도 blob_sha()와 비교 가능."""
    out = {}
    for item in list_dir(folder):
        if item.get("type") == "file" and item.get("name", "").endswith(".md"):
            out[item["name"]] = item.get("sha", "")
    return out


def _post_with_retry(url: str, json_body: dict, timeout: int, max_retries: int = 4):
    """GitHub 보조 속도제한(secondary rate limit, 403/429) 대응 — 잠깐 쉬었다 재시도.
    write_notes_batch가 blob을 수백 개 연달아 올릴 때 꼭 필요함 — 메모 65개는 괜찮았지만
    아카이브 534개에서 실제로 중간에 막혀 커밋 자체가 하나도 안 생겼던 장애(2026-12-11)를
    겪고 추가함. 성공(2xx)이거나 403/429가 아닌 실패(그 자리에서 바로 에러로 보여줘야 함)면
    즉시 반환, 403/429면 Retry-After(있으면 그 초만큼, 없으면 1→2→4→8초)만큼 쉬고 재시도."""
    delay = 1.0
    resp = None
    for attempt in range(max_retries):
        resp = requests.post(url, headers=_headers(), json=json_body, timeout=timeout)
        if resp.status_code not in (403, 429):
            return resp
        if attempt == max_retries - 1:
            return resp
        wait = resp.headers.get("Retry-After")
        time.sleep(float(wait) if wait else delay)
        delay *= 2
    return resp


def write_notes_batch(files: dict, commit_msg: str = "", *, expected_head: str | None = None) -> str | None:
    """여러 마크다운 파일을 한 커밋으로 올린다(Git Data API: blob들→tree→commit→ref).
    files={경로: 내용}. 비어있으면 아무 요청도 안 하고 None.
    반환: 새 커밋 sha(성공 시) / None(파일 없음)."""
    if not files:
        return None
    repo, branch = _repo(), _branch()

    r = requests.get(f"{_API}/repos/{repo}/git/ref/heads/{branch}", headers=_headers(), timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"브랜치 조회 실패 ({r.status_code}): {r.text[:200]}")
    base_commit_sha = r.json()["object"]["sha"]
    if expected_head and base_commit_sha != expected_head:
        raise RuntimeError("동기화 중 볼트가 수정되어 저장을 보류합니다. 다음 실행 때 재확인합니다.")

    rc = requests.get(f"{_API}/repos/{repo}/git/commits/{base_commit_sha}", headers=_headers(), timeout=15)
    if rc.status_code != 200:
        raise RuntimeError(f"base commit 조회 실패 ({rc.status_code}): {rc.text[:200]}")
    base_tree_sha = rc.json()["tree"]["sha"]

    tree_items = []
    for path, content in files.items():
        rb = _post_with_retry(
            f"{_API}/repos/{repo}/git/blobs",
            {"content": content, "encoding": "utf-8"}, timeout=20,
        )
        if rb.status_code not in (200, 201):
            raise RuntimeError(f"blob 생성 실패({path}): {rb.status_code} {rb.text[:200]}")
        tree_items.append({"path": path, "mode": "100644", "type": "blob", "sha": rb.json()["sha"]})
        time.sleep(0.12)  # GitHub 보조 속도제한 예방 — 연속 요청 사이 살짝 쉼

    rt = requests.post(
        f"{_API}/repos/{repo}/git/trees", headers=_headers(),
        json={"base_tree": base_tree_sha, "tree": tree_items}, timeout=30,
    )
    if rt.status_code not in (200, 201):
        raise RuntimeError(f"tree 생성 실패: {rt.status_code} {rt.text[:200]}")
    new_tree_sha = rt.json()["sha"]

    rcm = requests.post(
        f"{_API}/repos/{repo}/git/commits", headers=_headers(),
        json={
            "message": commit_msg or f"batch sync: {len(files)} files",
            "tree": new_tree_sha, "parents": [base_commit_sha],
        }, timeout=20,
    )
    if rcm.status_code not in (200, 201):
        raise RuntimeError(f"commit 생성 실패: {rcm.status_code} {rcm.text[:200]}")
    new_commit_sha = rcm.json()["sha"]

    rr = requests.patch(
        f"{_API}/repos/{repo}/git/refs/heads/{branch}", headers=_headers(),
        json={"sha": new_commit_sha}, timeout=15,
    )
    if rr.status_code not in (200, 201):
        raise RuntimeError(f"ref 업데이트 실패: {rr.status_code} {rr.text[:200]}")
    return new_commit_sha
