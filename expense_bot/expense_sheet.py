"""법인카드 영수증 캡쳐 → '연도별 HG 사용 내역' 구글시트 자동 기입.

bot/sheets.py(Archive 전용 스프레드시트)와는 완전히 다른 스프레드시트 —
같은 서비스계정(GOOGLE_CREDENTIALS_JSON, Calendar·Archive와 이미 공유된 그 계정)을
재사용하되, 이 시트도 그 서비스계정 이메일에 편집자 권한으로 공유돼 있어야 함.

시트 구조(월별 탭, 8행까지 안내문구+헤더, 9행부터 데이터):
  B 일자 | C 카드번호 | D 사용 사업장 | E 구매물품 | F 구매처 | G 목적 | H 금액 |
  I 전체 취소 | J 부분 취소 | K 구매자 | L 비고 | M 일괄 주문 번호 | N 수량
"""
import json
import logging
import os
import re
from datetime import date, datetime
from typing import Optional

import gspread
from google.oauth2.service_account import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# 카드번호 → 시트 드롭다운 표기값 / 사용 사업장 / 구매자. 새 카드가 생기면 여기만 추가.
CARD_INFO = {
    "3950": {"label": "3950(이희은)", "biz": "한강", "buyer": "이희은"},
    "2983": {"label": "2983(정주리)", "biz": "한강바", "buyer": "정주리"},
}

# 영수증에서 가장 자주 쓰는 목적 — 빠른 버튼 3개
PURPOSE_QUICK = ["매장 소모품", "칵테일 원재료", "직원 식대 및 복리후생비"]

# 시트 '목적' 열 드롭다운 전체 목록 (더보기용)
PURPOSE_ALL = [
    "티하우스 스터디", "목테일 스터디", "공간 운영 스터디", "직원 식대 및 복리후생비",
    "여비교통비", "매장 소모품", "사무실용 소모품", "기타", "교육훈련비",
    "커피 원재료", "티 원재료", "칵테일 원재료", "매장 비품", "루프탑 원재료",
    "도서", "피저스 비용",
]

HEADER_ROW = 8  # 1-indexed. 이 행이 열 제목, frozen
FIRST_DATA_ROW = HEADER_ROW + 1

_client: Optional[gspread.Client] = None


def _get_client() -> gspread.Client:
    global _client
    if _client is None:
        creds_json = os.getenv("GOOGLE_CREDENTIALS_JSON")
        if not creds_json:
            raise ValueError("GOOGLE_CREDENTIALS_JSON 환경변수가 설정되지 않았어요.")
        creds = Credentials.from_service_account_info(json.loads(creds_json), scopes=SCOPES)
        _client = gspread.authorize(creds)
    return _client


def _spreadsheet_id(d: date) -> str:
    # 기존 단일 파일 설정은 2026년 전용. 미등록 연도는 다른 장부에 쓰지 않는다.
    configured = os.getenv(f"HG_EXPENSE_SHEET_ID_{d.year}", "").strip()
    if configured:
        return configured
    if d.year != 2026:
        raise ValueError(f"{d.year}년 사용 내역 파일이 등록되지 않았어요.")
    return os.getenv("HG_EXPENSE_SHEET_ID", "1HXGrknv3zQXd2GX-iu1mJdVcR9u4avLDrdEzx-Bi3Ns")


def spreadsheet_url(d: date, gid: Optional[str] = None) -> str:
    base = f"https://docs.google.com/spreadsheets/d/{_spreadsheet_id(d)}/edit"
    return f"{base}#gid={gid}" if gid is not None else base


def month_tab_name(d: date) -> str:
    return f"{d.month}월"


def get_worksheet(d: date) -> gspread.Worksheet:
    wb = _get_client().open_by_key(_spreadsheet_id(d))
    name = month_tab_name(d)
    try:
        return wb.worksheet(name)
    except gspread.WorksheetNotFound:
        raise ValueError(f"{d.year}년 파일에서 '{name}' 탭을 찾지 못했어요 — 시트에 그 달 탭이 아직 없을 수 있어요.")


def check_access(d: date):
    """시작 시 파일 편집 권한과 월 탭 존재만 확인한다. 셀은 읽거나 쓰지 않는다."""
    from google.auth.transport.requests import AuthorizedSession

    logger = logging.getLogger(__name__)
    try:
        file_id = _spreadsheet_id(d)
        creds = Credentials.from_service_account_info(json.loads(os.environ["GOOGLE_CREDENTIALS_JSON"]), scopes=SCOPES)
        with AuthorizedSession(creds) as session:
            drive = session.get(f"https://www.googleapis.com/drive/v3/files/{file_id}",
                                params={"fields": "capabilities(canEdit)", "supportsAllDrives": "true"}, timeout=6)
            editable = drive.json().get("capabilities", {}).get("canEdit") if drive.ok else None
            sheets = session.get(f"https://sheets.googleapis.com/v4/spreadsheets/{file_id}",
                                 params={"fields": "sheets(properties(title,gridProperties(columnCount)))"}, timeout=6)
            tabs = [t["properties"] for t in sheets.json().get("sheets", [])] if sheets.ok else []
            tab = next((t for t in tabs if t["title"] == month_tab_name(d)), None)
            logger.info("expense access year=%d month=%d drive=%s edit=%s sheets=%s tab=%s columns=%s",
                        d.year, d.month, drive.status_code, editable, sheets.status_code,
                        tab is not None, (tab or {}).get("gridProperties", {}).get("columnCount"))
    except Exception as exc:
        logger.warning("expense access year=%d month=%d error=%s", d.year, d.month, type(exc).__name__)


def find_next_row(ws: gspread.Worksheet) -> int:
    """일자(B열) 기준, 헤더 다음부터 처음 비어있는 행(1-indexed).
    전체 열 마지막 값이 아니라 '데이터가 끊기는 첫 빈 줄'을 찾음 — 시트 아래쪽에
    남아있을 수 있는 지난달 잔여 데이터 등과 안 섞이게."""
    col_b = ws.col_values(2)
    row = FIRST_DATA_ROW
    while row - 1 < len(col_b) and (col_b[row - 1] or "").strip():
        row += 1
    return row


def _day_matches(sheet_date_text: str, iso_date: str) -> bool:
    try:
        d = datetime.strptime(iso_date, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return False
    if (sheet_date_text or "").strip() == iso_date:
        return True
    m = re.search(r"(\d+)\s*월\s*(\d+)\s*일", sheet_date_text or "")
    if not m:
        return False
    return int(m.group(1)) == d.month and int(m.group(2)) == d.day


def find_possible_duplicate(ws: gspread.Worksheet, last_row: int, iso_date: str, amount: int, merchant: str = "") -> Optional[dict]:
    """날짜와 금액이 같고 구매처가 같거나 한쪽이 비어 있으면 확인한다."""
    if last_row <= FIRST_DATA_ROW:
        return None
    rows = ws.get(f"B{FIRST_DATA_ROW}:N{last_row - 1}")
    for i, row in enumerate(rows, start=FIRST_DATA_ROW):
        # row는 B열부터 시작하므로 인덱스가 헤더 기준보다 하나씩 밀림: B=0,C=1,D=2,E=3,F=4,G=5,H=6
        if len(row) < 7:
            continue
        b, f_merchant, h_amount = row[0], row[4] if len(row) > 4 else "", row[6]
        if merchant and f_merchant.strip() and merchant.casefold() != f_merchant.strip().casefold():
            continue
        try:
            h_num = int((h_amount or "0").replace(",", ""))
        except ValueError:
            continue
        if h_num == amount and _day_matches(b, iso_date):
            return {"row": i, "item": row[3] if len(row) > 3 else "", "date": b}
    return None


def append_expense_row(ws: gspread.Worksheet, row: int, *, iso_date: str, card: str,
                        items: str, purpose: str, amount: int, order_no: str = "", merchant: str = "") -> None:
    info = CARD_INFO[card]
    # B~N, 1-indexed row. A(HY 체크박스)는 손대지 않고 비워둠(수기 확인용 체크라 자동으로 안 채움).
    # USER_ENTERED에서 이미지 판독 문자열이 수식으로 실행되지 않도록 한다.
    def literal(value):
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value

    values = [
        iso_date, info["label"], info["biz"], literal(items), literal(merchant), purpose, amount,
        "", "", info["buyer"], "", literal(order_no), "",
    ]
    ws.update(f"B{row}:N{row}", [values], value_input_option="USER_ENTERED")

