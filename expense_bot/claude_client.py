"""직장용 봇 전용 LLM 클라이언트 — bot/claude_client.py와 완전히 독립.

지금은 영수증 사진 인식(비전) 하나뿐이지만, 이후 다른 직장 업무 기능이
추가되면 이 파일에 같이 늘어날 예정.
"""
import json
import os
import re
from typing import Optional

from openai import OpenAI

FAST_MODEL = os.getenv("OPENAI_FAST_MODEL", "gpt-5-mini")
CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-5")

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    return _client


def _complete(model: str, messages: list[dict], max_tokens: int) -> str:
    resp = _get_client().chat.completions.create(
        model=model,
        max_completion_tokens=max_tokens,
        messages=messages,
    )
    return (resp.choices[0].message.content or "").strip()


def _image_block(image_bytes: bytes) -> dict:
    import base64 as _b64
    b64 = _b64.b64encode(image_bytes).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


def extract_receipt(image_bytes: bytes, now_kst_str: str) -> dict:
    """쿠팡 결제 영수증/확인 화면 캡쳐에서 구매물품·날짜·금액·주문번호를 추출합니다(CHAT_MODEL, 비전).
    반환: {"is_receipt": bool, "date": "YYYY-MM-DD"|None, "amount": int|None,
           "items_summary": str, "order_no": str}"""
    ask = (
        f"현재 한국 시간: {now_kst_str}\n"
        "이 사진은 쿠팡 결제/주문 확인 화면 캡쳐야. 다음 JSON만 반환해:\n"
        "{\n"
        '  "is_receipt": true/false,  // 쿠팡 결제·주문 내역 화면이 맞는지\n'
        '  "date": "YYYY-MM-DD",      // 실제 결제일. 연도가 안 보이면 위 현재 시간 기준으로 추정\n'
        '  "amount": 0,               // 최종 결제금액(원), 숫자만\n'
        '  "items_summary": "",       // 아래 작성 규칙을 따른 구매물품 요약\n'
        '  "order_no": ""             // 주문번호/일괄주문번호. 안 보이면 빈 문자열\n'
        "}\n\n"
        "구매물품 작성 규칙:\n"
        "- 브랜드명, 상세 옵션, 불필요한 상품 설명은 생략\n"
        "- 상품명 뒤에 수량만 간단히 표기 (예: '라임 3', '매일우유 8')\n"
        "- 여러 상품은 쉼표로 구분\n"
        "- 화면에서 확인할 수 없는 수량은 임의로 추정하지 않음 (수량 표기 생략)\n"
        "- 묶음 주문에서 전체 상품 구성이 다 안 보이면 마지막에 '외'를 붙임\n"
        "- 상품 규격·포장 단위·전체 주문 건수를 구매 수량과 혼동하지 않음\n\n"
        "쿠팡 화면이 아니거나 결제 정보를 읽을 수 없으면 is_receipt를 false로."
    )
    content = [_image_block(image_bytes), {"type": "text", "text": ask}]
    try:
        raw = _complete(CHAT_MODEL, [{"role": "user", "content": content}], 500)
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            data = json.loads(m.group())
            return {
                "is_receipt": bool(data.get("is_receipt")),
                "date": data.get("date"),
                "amount": data.get("amount"),
                "items_summary": (data.get("items_summary") or "").strip(),
                "order_no": (data.get("order_no") or "").strip(),
            }
    except Exception:
        pass
    return {"is_receipt": False, "date": None, "amount": None, "items_summary": "", "order_no": ""}
