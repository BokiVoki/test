"""Supabase 원본을 읽고 같은 시점의 볼트와 비교한다. 원본이나 예전 파일은 삭제하지 않는다."""
import base64
import threading
from functools import wraps

import requests

from . import vault

_lock = threading.Lock()
PERSONAL = "<!-- haru:personal -->"


def serialized(fn):
    """한 프로세스에서 수동/예약 작업이 동시에 같은 브랜치를 바꾸지 않게 한다."""
    @wraps(fn)
    def run(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)
    return run


def rows(url, key, owner, table, select):
    """서버 쪽 페이지 제한이 작아도 마지막 행까지 읽는다."""
    params = {"select": select, "owner": f"eq.{owner}", "order": "id.asc", "limit": 500}
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Prefer": "count=exact"}
    result, seen = [], set()
    total = None
    while True:
        response = requests.get(f"{url}/rest/v1/{table}", headers=headers,
                                params={**params, "offset": len(result)}, timeout=20)
        response.raise_for_status()
        page = response.json()
        count = response.headers.get("Content-Range", "").split("/")[-1]
        if count.isdigit():
            if total is not None and total != int(count):
                raise RuntimeError("읽는 중 자료 수가 바뀌었습니다. 다시 동기화해 주세요.")
            total = int(count)
        if not page:
            if total is not None and total != len(result):
                raise RuntimeError("원본 목록이 불완전합니다.")
            return result
        for item in page:
            if item["id"] in seen:
                raise RuntimeError("원본 페이지 중복")
            seen.add(item["id"])
        result.extend(page)
        if len(result) == total:
            return result


def _git(path):
    r = requests.get(f"{vault._API}/repos/{vault._repo()}/git/{path}",
                     headers=vault._headers(), timeout=30)
    r.raise_for_status()
    return r.json()


class Snapshot:
    """폴더 조회 실패와 빈 폴더를 구분하고, 검증한 커밋에 대해서만 작성한다."""
    def __init__(self):
        self.head = _git(f"ref/heads/{vault._branch()}")["object"]["sha"]
        tree = _git(f"commits/{self.head}")["tree"]["sha"]
        listing = _git(f"trees/{tree}?recursive=1")
        if listing.get("truncated") is not False:
            raise RuntimeError("볼트 목록 일부가 누락되어 저장을 중단했습니다.")
        self.files = {e["path"]: e["sha"] for e in listing["tree"] if e["type"] == "blob"}
        self.changes = {}
        self.seen = set()

    def note(self, path, body):
        if path in self.seen:
            raise RuntimeError("같은 파일명으로 변환되는 항목이 있습니다. 제목을 구분해 주세요.")
        self.seen.add(path)
        sha = self.files.get(path)
        if sha == vault.blob_sha(body):
            return False
        if sha:
            blob = _git(f"blobs/{sha}")
            old = base64.b64decode(blob["content"]).decode("utf-8")
            if vault.blob_sha(old) != sha:
                raise RuntimeError("노트 내용을 검증할 수 없습니다.")
            # 생성기가 기록한 종류 및 원본 ID가 다르면 다른 문서로 취급한다.
            if old.splitlines()[:3] != body.splitlines()[:3]:
                raise RuntimeError("기존 노트와 원본 ID가 다릅니다. 수동 확인이 필요합니다.")
            marker = "\n" + PERSONAL
            before, sep, personal = old.partition(marker)
            if sep:
                body = body.rstrip("\n") + "\n" * (len(before)-len(before.rstrip("\n"))) + sep + personal
                if old == body:
                    return False
        self.changes[path] = body
        return True

    def hubs(self, names):
        for name in sorted(names):
            path = f"Hubs/{name}.md"
            if path not in self.files:
                self.changes[path] = vault.hub_note_content(name)

    def commit(self, message):
        if self.changes:
            vault.write_notes_batch(self.changes, commit_msg=message, expected_head=self.head)
