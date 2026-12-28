import json
import os
import re
from typing import Optional

from openai import OpenAI

from .models import ContentEntry, ParsedIntent, CONTENT_TYPES, STATUS_VALUES
from .mode_prompts import PROMPTS

# 빠른 파싱용(투두/리마인더/아카이브 의도 추출 등)과 대화/요약용 모델을 분리.
# env로 오버라이드 가능 — 다른 모델로 바꾸고 싶으면 이 두 변수만 바꾸면 됨.
FAST_MODEL = os.getenv("OPENAI_FAST_MODEL", "gpt-5-mini")
CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-5")

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    return _client


def _complete(model: str, messages: list[dict], max_tokens: int) -> str:
    """OpenAI Chat Completions 호출 공통 래퍼. 응답 텍스트만 반환."""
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


def parse_archive_message(text: str, known_titles: list[str]) -> ParsedIntent:
    """
    자연어 메시지를 파싱하여 아카이브 관련 의도를 추출합니다.
    빠른 응답을 위해 경량 모델(FAST_MODEL)을 사용합니다.
    """
    titles_str = json.dumps(known_titles, ensure_ascii=False)
    system = f"""당신은 콘텐츠 아카이브 비서입니다. 사용자 메시지를 파싱하여 JSON만 반환하세요.

아카이브에 등록된 제목 목록:
{titles_str}

반환할 JSON 스키마:
{{
  "action": "string",        // record_progress | add_new | mark_status | rate | query | recommend | note | unknown
  "title": "string|null",    // 제목 (위 목록에서 유사한 것 매칭)
  "content_type": "string|null", // {CONTENT_TYPES}
  "progress": "string|null", // "87화", "5화", "3장", "Ep.12", "Page 203" 형식
  "status": "string|null",   // {STATUS_VALUES}
  "rating": "number|null",   // 1-10
  "note": "string|null",
  "author": "string|null",   // 작가/감독/제작자
  "year_watched": "string|null", // 감상한 연도 (예: "2026")
  "publisher": "string|null", // 출판사/제작사/방송사
  "query_text": "string|null",
  "recommend_context": "string|null",
  "confidence": "number"     // 0.0-1.0
}}

규칙:
- "봤어", "읽었어", "들었어" 등 → record_progress (status는 in_progress 유지)
- "다 봤어", "완료", "끝냈어", "다 읽었어" → mark_status (status: completed)
- "추가해줘", "등록해줘", "시작할 거야" → add_new
- "중단", "그만 봤어", "드랍" → mark_status (status: dropped)
- "점 줘", "평점", "점수" → rate
- "추천해줘", "뭐 볼까" → recommend
- "보여줘", "목록", "뭐 봤더라" → query
- 제목은 목록과 유사한 것이 있으면 반드시 매칭
- "다 봤어" + 평점이 함께 오면 action은 mark_status, rating에 값 포함
- "작가", "감독" 언급되면 author 필드에 저장
- "년에 봤어", "년도에" 언급되면 year_watched에 연도만 저장

JSON만 반환하고 다른 텍스트는 절대 포함하지 마세요."""

    try:
        raw = _complete(FAST_MODEL, [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ], 512)
        # JSON 블록 추출 (마크다운 코드블록 처리)
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        data = json.loads(raw)
        return ParsedIntent(
            action=data.get("action", "unknown"),
            title=data.get("title"),
            content_type=data.get("content_type"),
            progress=data.get("progress"),
            status=data.get("status"),
            rating=data.get("rating"),
            note=data.get("note"),
            author=data.get("author"),
            year_watched=data.get("year_watched"),
            publisher=data.get("publisher"),
            query_text=data.get("query_text"),
            recommend_context=data.get("recommend_context"),
            confidence=float(data.get("confidence", 1.0)),
            raw_message=text,
        )
    except Exception:
        return ParsedIntent(action="unknown", raw_message=text, confidence=0.0)


def chat(mode: str, user_message: str, context: str = "", history: list[dict] | None = None, memo_context: str = "") -> str:
    """
    모드별 시스템 프롬프트로 대화합니다(CHAT_MODEL).
    memo_context: Memos 시트에서 불러온 저장 메모
    context: 아카이브 데이터 등 기타 컨텍스트
    """
    system = PROMPTS.get(mode, PROMPTS["secretary"])
    if memo_context:
        system = f"{system}\n\n---\n📌 저장된 메모 (과거 대화/결정 요약, 항상 참고):\n{memo_context}"
    if context:
        system = f"{system}\n\n---\n현재 사용자 아카이브 데이터:\n{context}"

    messages = [{"role": "system", "content": system}]
    messages.extend(history or [])
    messages.append({"role": "user", "content": user_message})

    return _complete(CHAT_MODEL, messages, 1024)


def get_recommendations(query: str, entries: list[ContentEntry]) -> str:
    """
    아카이브 전체를 컨텍스트로 넘겨 추천을 받습니다.
    """
    if not entries:
        archive_text = "아직 아카이브가 비어있어요."
    else:
        lines = []
        for e in entries:
            parts = [f"- {e.title} ({e.type})"]
            if e.rating:
                parts.append(f"평점 {e.rating}")
            if e.status:
                parts.append(e.status)
            if e.tags:
                parts.append(f"태그: {e.tags}")
            if e.notes:
                parts.append(f"메모: {e.notes[:50]}")
            lines.append(" | ".join(parts))
        archive_text = "\n".join(lines)

    prompt = f"""사용자의 콘텐츠 아카이브:
{archive_text}

사용자 요청: {query}

아카이브를 참고해서:
1. 아카이브 내에서 아직 완료 안 한 것 중 관련 있는 것 추천 (있다면)
2. 아카이브 취향 분석 기반 새로운 추천 2-3개

간결하게 한국어로 답변해주세요."""

    return chat("secretary", prompt)


def parse_reminder_times(user_input: str, now_kst_str: str) -> list[dict]:
    """
    자연어 리마인더 입력을 파싱. 여러 날짜도 처리.
    "내일, 모레, 글피 오전 9시 / 약 먹기" → [{trigger_at, repeat, reminder_text}, ...]
    """
    raw = _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            f"현재 한국 시간: {now_kst_str}\n"
            f"리마인더 요청: \"{user_input}\"\n\n"
            "다음 JSON 배열만 반환하세요 (다른 텍스트 없이):\n"
            "[\n"
            "  {\"trigger_at\": \"YYYY-MM-DDTHH:MM:SS\", \"repeat\": \"none\", \"reminder_text\": \"알림 내용\"},\n"
            "  ...\n"
            "]\n\n"
            "규칙:\n"
            "- repeat 값: none | daily | weekly | monthly\n"
            "- 시간 없으면 09:00:00 기본값\n"
            "- '내일, 모레, 글피' 처럼 여러 날짜면 각각 별도 항목으로\n"
            "- '매일', '매주', '매달' → repeat 설정\n"
            "- '/' 앞은 시간/날짜, '/' 뒤는 reminder_text\n"
            "- reminder_text는 간결하게"
        ),
    }], 400)
    m = re.search(r'\[.*\]', raw, re.DOTALL)
    if m:
        return json.loads(m.group())
    # 단일 객체 응답 fallback
    m2 = re.search(r'\{.*?\}', raw, re.DOTALL)
    if m2:
        return [json.loads(m2.group())]
    raise ValueError(f"파싱 실패: {raw}")


def parse_reminder_time(user_input: str, now_kst_str: str) -> dict:
    """
    자연어 리마인더 입력을 파싱합니다.
    예: "내일 오전 9시 / 약 먹기" → {"trigger_at": "...", "repeat": "none", "reminder_text": "약 먹기"}
    """
    raw = _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            f"현재 한국 시간: {now_kst_str}\n"
            f"리마인더 요청: \"{user_input}\"\n\n"
            "다음 JSON만 반환하세요 (다른 텍스트 없이):\n"
            "{\n"
            "  \"trigger_at\": \"YYYY-MM-DDTHH:MM:SS\",\n"
            "  \"repeat\": \"none\",\n"
            "  \"reminder_text\": \"알림 내용\"\n"
            "}\n\n"
            "규칙:\n"
            "- repeat 값: none | daily | weekly | monthly\n"
            "- 시간 없으면 09:00:00 기본값\n"
            "- '매일', '매주', '매달' 키워드로 repeat 결정\n"
            "- reminder_text는 간결하게 (예: '약 먹기', '주간 계획 세우기')\n"
            "- '/' 앞은 시간, '/' 뒤는 reminder_text로 사용"
        ),
    }], 200)
    m = re.search(r'\{.*?\}', raw, re.DOTALL)
    if m:
        return json.loads(m.group())
    raise ValueError(f"시간 파싱 실패: {raw}")


def parse_todo(user_input: str, now_kst_str: str) -> dict:
    """
    자연어 투두+알람 파싱. 여러 개 동시 등록 지원.
    반환: {
      "action": "add|complete|delete|list|cancel_alarms",
      "items": [
        {"text": "...", "due_date": "YYYY-MM-DD or null",
         "trigger_at": "YYYY-MM-DDTHH:MM:SS or null", "repeat": "none"}
      ]
    }
    단일 투두도 items 배열로 반환.
    """
    raw = _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            f"현재 한국 시간: {now_kst_str}\n"
            f"투두/알람 요청: \"{user_input}\"\n\n"
            "다음 JSON만 반환하세요:\n"
            "{\n"
            "  \"action\": \"add\",\n"
            "  \"items\": [\n"
            "    {\"text\": \"할 일 내용\", \"due_date\": null, \"trigger_at\": null, \"repeat\": \"none\"}\n"
            "  ]\n"
            "}\n\n"
            "action 규칙:\n"
            "- add: 추가/등록/할 일 생성/리마인더 설정\n"
            "- complete: 완료/했어/끝냈어/체크 (items에 완료할 항목)\n"
            "- delete: 삭제/지워/제거 (items에 삭제할 항목) ← 특정 항목명 뒤에 '취소'가 붙어도 delete\n"
            "- list: 목록/보여/리스트/미완료/남은/못 한/안 한/뭐 해야/확인/조회\n"
            "- cancel_alarms: '모든/전부/다' + '알람/알림' + '취소/꺼/해제'가 모두 있을 때만. 의문문('왜','어떻게','뭐')이면 절대 사용 금지. 특정 항목명이 있으면 delete 사용.\n"
            "여러 개 등록: '투두 A, B, C' 또는 줄바꿈 → items 배열에 각각 추가\n"
            "공통 시간/반복이 있으면 각 item에 동일하게 적용\n"
            "trigger_at 규칙:\n"
            "- 구체적인 시각 언급 시 → 해당 시각 (예: '내일 오전 9시' → 내일T09:00:00)\n"
            "- 날짜만 언급 시 → 해당 날 09:00:00\n"
            "- '이번 주 금요일' → 현재 날짜 기준 해당 주의 금요일 (현재 날짜의 요일 참고)\n"
            "- '다음 주 월요일' → 다음 주 월요일 (7일 이상 이후)\n"
            "- 시간/날짜 없으면 → null\n"
            "due_date: '~까지' 마감일. trigger_at 있으면 null\n"
            "repeat: 매일→daily, 매주→weekly, 매달→monthly\n"
            "  N분마다/N시간마다/N일마다 → after:분수\n"
            "  예: 2시간마다→after:120, 30분마다→after:30\n"
            "  없으면→none\n"
            "text: 핵심 할 일만 (투두/시간/날짜/마다 키워드 제외)"
        ),
    }], 600)
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if m:
        result = json.loads(m.group())
        # 하위 호환: 구버전 단일 text 필드 → items 변환
        if "text" in result and "items" not in result:
            result["items"] = [{"text": result.pop("text"),
                                 "due_date": result.pop("due_date", None),
                                 "trigger_at": result.pop("trigger_at", None),
                                 "repeat": result.pop("repeat", "none")}]
        return result
    raise ValueError(f"파싱 실패: {raw}")




def parse_cycle_message(text: str, now_str: str) -> dict:
    """
    생리주기 관련 자연어 파싱.
    반환: {
      "action": "start_period|end_period|query_status|query_next",
      "date": "2026-04-06",
      "note": ""
    }
    """
    raw = _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            f"현재 한국 시간: {now_str}\n"
            f"사용자 입력: \"{text}\"\n\n"
            "다음 JSON만 반환하세요:\n"
            "{\n"
            "  \"action\": \"query_status\",\n"
            "  \"date\": \"2026-04-06\",\n"
            "  \"note\": \"\"\n"
            "}\n\n"
            "action 규칙:\n"
            "- start_period: 생리 시작/시작했어/생리했어/생리 왔어\n"
            "- end_period: 생리 끝/끝났어\n"
            "- query_status: 지금 몇 기야/어느 단계/현재 주기/지금 어때\n"
            "- query_next: 생리 언제야/다음 생리/예정일\n"
            "date 규칙: 명시적 날짜 있으면 변환, 없으면 오늘 날짜\n"
            "note: 증상이나 메모 있으면 포함"
        ),
    }], 200)
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if m:
        return json.loads(m.group())
    return {"action": "query_status", "date": now_str[:10], "note": ""}



def summarize_conversation(history: list[dict], mode: str) -> str:
    """대화 히스토리를 핵심 내용으로 요약"""
    if not history:
        return ""
    conv = "\n".join(
        f"{'사용자' if m['role'] == 'user' else '봇'}: {m['content']}"
        for m in history
    )
    mode_kr = {"finance": "금융", "consultant": "컨설턴트", "secretary": "비서"}.get(mode, mode)
    return _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            f"다음은 {mode_kr} 관련 대화예요. 핵심 내용을 구조화해서 메모 형식으로 요약해주세요.\n"
            "날짜/수치/결론 위주로, 나중에 다시 봤을 때 바로 이해할 수 있게.\n\n"
            f"{conv}"
        ),
    }], 600)


def detect_important_decision(assistant_reply: str) -> bool:
    """에이전트 답변에 중요 결정/피드백이 포함됐는지 빠르게 판단(FAST_MODEL)"""
    raw = _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            "다음 인스타그램 팀 에이전트 답변에 나중에 기억해야 할 중요한 결정, 확정된 방향, "
            "구체적 수치/스펙, 피드백이 포함됐나요? yes 또는 no로만 답하세요.\n\n"
            f"{assistant_reply[:800]}"
        ),
    }], 10)
    return raw.lower().startswith("yes")


def summarize_instagram_decision(reply: str, agent: str) -> str:
    """인스타그램 에이전트 답변에서 핵심 결정/피드백만 추출"""
    agent_kr = {"designer": "디자이너", "writer": "작가", "manager": "매니저"}.get(agent, agent)
    return _complete(FAST_MODEL, [{
        "role": "user",
        "content": (
            f"인스타그램 {agent_kr} 에이전트 답변에서 중요 결정/확정 사항/수치를 "
            "한 줄~세 줄로 요약해주세요. 없으면 빈 문자열만 반환.\n\n"
            f"{reply[:1000]}"
        ),
    }], 300)


def answer_query(query: str, entries: list[ContentEntry]) -> str:
    """
    자연어 쿼리에 맞게 아카이브를 필터링/요약합니다.
    """
    if not entries:
        return "아직 아카이브가 비어있어요."

    lines = [f"- {e.title} | {e.type} | {e.status} | 진행: {e.progress} | 평점: {e.rating or '-'} | 날짜: {e.date_updated}" for e in entries]
    archive_text = "\n".join(lines)

    prompt = f"""아카이브:
{archive_text}

질문: {query}

질문에 맞게 관련 항목만 추려서 간결하게 한국어로 답변해주세요."""

    return chat("secretary", prompt)


def instagram_chat(agent: str, user_message: str, history: list[dict] | None = None, figma_context: str = "", memo_context: str = "") -> str:
    """인스타그램 팀 에이전트 대화(CHAT_MODEL)"""
    from .instagram_prompts import INSTAGRAM_PROMPTS
    system = INSTAGRAM_PROMPTS.get(agent, INSTAGRAM_PROMPTS["manager"])
    if figma_context:
        system = f"{system}\n\n---\n현재 피그마 컴포넌트 현황:\n{figma_context}"
    if memo_context:
        system = f"{system}\n\n---\n이전 저장 메모 (중요 결정/피드백):\n{memo_context}"

    messages = [{"role": "system", "content": system}]
    messages.extend(history or [])
    messages.append({"role": "user", "content": user_message})

    return _complete(CHAT_MODEL, messages, 2048)
