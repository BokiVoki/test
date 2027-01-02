"""직장용 봇 — 지금은 법인카드 영수증 정산 하나뿐, 이후 다른 직장 업무
기능이 계속 추가될 예정 (일정비서봇/인박스봇과는 독립된 세 번째 봇).

환경변수:
- EXPENSE_BOT_TOKEN   : @BotFather 로 새로 발급한 세 번째 봇 토큰
- TELEGRAM_USER_ID    : 본인만 사용하도록 제한 (다른 두 봇과 공유 가능)
- OPENAI_API_KEY      : 영수증 비전 인식용 (다른 봇들과 공유 가능)
- GOOGLE_CREDENTIALS_JSON : '연도별 HG 사용 내역' 시트 쓰기용 서비스계정
  (Calendar·Archive에 이미 쓰는 그 계정을 재사용 — 이 시트에도 편집자로 공유해둬야 함)
- HG_EXPENSE_SHEET_ID : 2026년 기존 파일 설정
- HG_EXPENSE_SHEET_ID_YYYY : 연도별 파일 ID. 미등록 연도와 없는 월 탭에는 쓰지 않음
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

from . import claude_client, expense_sheet

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

# chat_id → {date, amount, items, order_no, card, purpose} : 영수증 인식 뒤 카드/목적 선택 대기 중
_pending_receipt: dict[int, dict] = {}


def _now_kst() -> datetime:
    return datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)


def _auth(update: Update) -> bool:
    allowed = os.getenv("TELEGRAM_USER_ID", "")
    user_id = str(update.effective_user.id) if update.effective_user else ""
    if not allowed:
        return False
    return user_id == allowed.strip()


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _auth(update):
        return
    await update.message.reply_text(
        "💼 직장용 봇\n\n"
        "지금은 이것 하나예요:\n"
        "📦 영수증이나 주문·배송조회 화면을 사진으로 보내주세요. 구매처가 안 보이면 빈칸으로 둬요.\n구매처는 ‘구매처 선택’에서 변경하거나 비워둘 수 있어요.\n품목명을 바꾸려면 목적 선택 전에 ‘품목명 수정’을 누르고 새 이름을 보내주세요.\n"
        "'연도별 HG 사용 내역' 시트에 저장하려면 카드와 목적을 골라주세요. 영수증 날짜로 연도와 월을 선택해요.\n\n"
        "앞으로 다른 직장 업무 기능도 여기에 추가될 예정이에요.",
    )


# ── 법인카드 영수증 캡쳐 → 'HG 사용 내역' 시트 자동 기입 ──────────────

def _edit_row():
    return [InlineKeyboardButton("✏️ 품목명 수정", callback_data="rcpt:edit"),
            InlineKeyboardButton("🏪 구매처 선택", callback_data="rcpt:shop")]


def _merchant_choices(state, private):
    # 최근 구매처는 본인과의 개인 대화에서만 표시한다.
    choices = []
    seen = set()
    def add(value):
        name = str(value or "").strip()
        if name and len(name) <= 100 and name.casefold() not in seen:
            choices.append(name)
            seen.add(name.casefold())

    add(state.get("detected_merchant"))
    add("쿠팡")
    if private:
        try:
            day = datetime.strptime(state["date"], "%Y-%m-%d").date()
            ws = expense_sheet.get_worksheet(day)
            for name in reversed(ws.col_values(6)[expense_sheet.FIRST_DATA_ROW - 1:]):
                add(name)
                if len(choices) >= 8:
                    break
        except Exception as exc:
            logger.warning("merchant list unavailable type=%s", type(exc).__name__)
    return choices


def _merchant_keyboard(choices):
    buttons = [InlineKeyboardButton(name, callback_data=f"rcpt:pick:{i}")
               for i, name in enumerate(choices)]
    rows = [buttons[i:i+2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton("✏️ 직접 입력", callback_data="rcpt:custom"),
                 InlineKeyboardButton("빈칸으로 저장", callback_data="rcpt:blank")])
    rows.append([InlineKeyboardButton("‹ 기존 구매처 유지", callback_data="rcpt:keep")])
    return InlineKeyboardMarkup(rows)


def _receipt_card_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{c} {info['buyer']} ({info['biz']})", callback_data=f"rcpt:card:{c}")]
        for c, info in expense_sheet.CARD_INFO.items()
    ]
    rows.append(_edit_row())
    rows.append([InlineKeyboardButton("❌ 취소", callback_data="rcpt:cancel")])
    return InlineKeyboardMarkup(rows)


def _receipt_purpose_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(p, callback_data=f"rcpt:purpose:q{i}")]
            for i, p in enumerate(expense_sheet.PURPOSE_QUICK)]
    rows.append([InlineKeyboardButton("📂 더보기", callback_data="rcpt:more")])
    rows.append(_edit_row())
    rows.append([InlineKeyboardButton("❌ 취소", callback_data="rcpt:cancel")])
    return InlineKeyboardMarkup(rows)


def _receipt_purpose_all_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(p, callback_data=f"rcpt:purpose:a{i}")]
            for i, p in enumerate(expense_sheet.PURPOSE_ALL)]
    rows.append(_edit_row())
    rows.append([InlineKeyboardButton("‹ 뒤로", callback_data="rcpt:back")])
    return InlineKeyboardMarkup(rows)


def _receipt_summary_text(state: dict, extra: str = "") -> str:
    lines = [
        "📦 영수증 인식 완료",
        f"날짜: {state.get('date') or '?'}",
        f"구매처: {state.get('merchant') or '빈칸으로 저장'}",
        f"품목명: {state.get('items') or '?'}",
        f"금액: {state.get('amount'):,}원" if state.get('amount') else "금액: ?",
    ]
    if state.get("item_price"):
        lines.append("⚠️ 상품 표시가예요. 실제 결제액을 확인해 주세요.")
    if extra:
        lines.append("")
        lines.append(extra)
    return "\n".join(lines)


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """영수증 캡쳐 사진 → 비전으로 날짜/금액/구매물품을 읽고
    카드·목적을 버튼으로 받아 'HG 사용 내역' 시트에 바로 기입."""
    if not _auth(update):
        return

    chat_id = update.message.chat_id
    await update.message.chat.send_action("typing")

    photo = update.message.photo[-1]
    tg_file = await context.bot.get_file(photo.file_id)
    file_bytes = bytes(await tg_file.download_as_bytearray())

    now_kst = _now_kst()
    try:
        data = claude_client.extract_receipt(file_bytes, now_kst.strftime("%Y-%m-%d %H:%M"))
    except claude_client.RecognitionError as exc:
        await update.message.reply_text(str(exc))
        return
    del file_bytes  # 사진 원본은 분석에만 쓰고 더 안 들고 있음

    if not data.get("is_receipt"):
        await update.message.reply_text(
            "🤔 구매 내역을 찾지 못했어요. 주문 날짜와 금액이 보이는 영수증이나 배송조회 화면을 보내주세요."
        )
        return
    if not data.get("date") or not data.get("amount"):
        await update.message.reply_text(
            "🤔 날짜나 금액을 읽지 못했어요. 더 선명하게 캡쳐해서 다시 보내주세요."
        )
        return

    state = {
        "date": data["date"],
        "amount": int(data["amount"]),
        "detected_merchant": data.get("merchant", ""),
        "merchant": data.get("merchant", ""),
        "item_price": data.get("item_price", False),
        "items": data.get("items_summary") or "",
        "order_no": data.get("order_no") or "",
        "card": None,
        "purpose": None,
    }
    text, keyboard = _review(state)
    sent = await update.message.reply_text(text, reply_markup=keyboard)
    state["message_id"] = sent.message_id
    _pending_receipt[chat_id] = state


def _review(state):
    if state.get("confirm"):
        return _receipt_summary_text(state, state["warning"] + f"{state['amount']:,}원을 시트에 저장할까요?"), InlineKeyboardMarkup([
            _edit_row(),
            [InlineKeyboardButton("✅ 이 금액으로 저장", callback_data="rcpt:confirm_dup"),
             InlineKeyboardButton("❌ 취소", callback_data="rcpt:cancel")],
        ])
    if state["card"]:
        keyboard = _receipt_purpose_all_keyboard if state.get("more") else _receipt_purpose_keyboard
        return _receipt_summary_text(state, "목적을 선택해주세요 👇"), keyboard()
    return _receipt_summary_text(state, "카드를 선택해주세요 👇"), _receipt_card_keyboard()


async def item_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _auth(update):
        return
    message = update.message
    state = _pending_receipt.get(message.chat_id)
    if not state or state.get("editing") not in ("items", "merchant"):
        return
    reply = message.reply_to_message
    if reply and reply.message_id != state["message_id"]:
        return
    if not reply and message.chat.type != "private":
        return
    field = state["editing"]
    label, limit = ("구매처", 100) if field == "merchant" else ("품목명", 300)
    value = message.text.strip()
    if not value or len(value) > limit:
        await message.reply_text(f"{label} 입력은 1~{limit}자로 해 주세요.")
        return
    updated = dict(state, editing=False)
    updated[field] = value
    if field == "merchant" and not await _refresh_warning(updated, message.reply_text):
        return
    text, keyboard = _review(updated)
    sent = await message.reply_text(f"✏️ {label} 수정 완료\n" + text, reply_markup=keyboard)
    updated["message_id"] = sent.message_id
    _pending_receipt[message.chat_id] = updated


def _duplicate_warning(state):
    d = datetime.strptime(state["date"], "%Y-%m-%d").date()
    ws = expense_sheet.get_worksheet(d)
    last_row = expense_sheet.find_next_row(ws)
    dup = expense_sheet.find_possible_duplicate(ws, last_row, state["date"], state["amount"], state["merchant"])
    return (f"⚠️ {dup['row']}행에 같은 날짜·금액의 내역이 있어요.\n"
            f"(기존: {dup['item'] or '?'})\n" if dup else "")


async def _refresh_warning(state, notify):
    if state.get("confirm"):
        try:
            state["warning"] = await asyncio.to_thread(_duplicate_warning, state)
        except Exception:
            await notify("중복 확인에 실패했어요. 구매처를 다시 선택하거나 입력해 주세요.")
            return False
    return True


async def _finalize_receipt(query, chat_id: int, state: dict):
    """카드+목적이 다 정해진 뒤 — 중복 의심 건이면 한 번 더 확인받고, 아니면 바로 기입."""
    try:
        warning = _duplicate_warning(state)
    except Exception as e:
        _pending_receipt.pop(chat_id, None)
        await query.edit_message_text(f"❌ 시트 확인 중 오류가 났어요: {e}")
        return

    if warning or state["item_price"]:
        state["confirm"] = True
        state["warning"] = warning
        text, keyboard = _review(state)
        await query.edit_message_text(text, reply_markup=keyboard)
        return

    await _write_receipt_row(query, chat_id, state)


async def _write_receipt_row(query, chat_id: int, state: dict):
    try:
        d = datetime.strptime(state["date"], "%Y-%m-%d").date()
        ws = expense_sheet.get_worksheet(d)
        row = expense_sheet.find_next_row(ws)
        expense_sheet.append_expense_row(
            ws, row,
            iso_date=state["date"], card=state["card"], items=state["items"],
            purpose=state["purpose"], amount=state["amount"], order_no=state["order_no"], merchant=state["merchant"],
        )
    except Exception as e:
        await query.edit_message_text(f"❌ 시트 입력 중 오류가 났어요: {e}")
        return
    finally:
        _pending_receipt.pop(chat_id, None)

    info = expense_sheet.CARD_INFO[state["card"]]
    gid = ws.id
    await query.edit_message_text(
        "✅ 영수증 입력 완료\n"
        f"{d.year}년 {expense_sheet.month_tab_name(d)} 탭 {row}행\n"
        f"날짜: {state['date']}\n"
        f"카드: {info['label']} · 사업장: {info['biz']} · 구매자: {info['buyer']}\n"
        f"구매처: {state['merchant'] or '빈칸'}\n"
        f"품목명: {state['items']}\n"
        f"목적: {state['purpose']}\n"
        f"금액: {state['amount']:,}원\n\n"
        f"시트에서 보기 {expense_sheet.spreadsheet_url(d, gid)}",
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not _auth(update):
        await query.answer("본인만 선택할 수 있어요.", show_alert=True)
        return
    data = query.data
    chat_id = query.message.chat_id
    state = _pending_receipt.get(chat_id)

    if state is None or state["message_id"] != query.message.message_id:
        await query.answer("최근 영수증 메시지에서 선택해 주세요.", show_alert=True)
        return
    await query.answer()
    if data == "rcpt:cancel":
        _pending_receipt.pop(chat_id, None)
        await query.edit_message_text("❌ 취소했어요.")
        return

    editing = state.get("editing")
    if editing and data == "rcpt:keep":
        text, keyboard = _review(state)
        await query.edit_message_text(text, reply_markup=keyboard)
        state["editing"] = False
        return
    if not editing and data == "rcpt:shop":
        choices = await asyncio.to_thread(_merchant_choices, state, query.message.chat.type == "private")
        await query.edit_message_text(
            _receipt_summary_text(state, "구매처를 고르거나 직접 입력해 주세요."),
            reply_markup=_merchant_keyboard(choices),
        )
        state.update(editing="choices", choices=choices)
        return
    if editing == "choices" and (data == "rcpt:blank" or data.startswith("rcpt:pick:")):
        merchant = ""
        if data != "rcpt:blank":
            code = data.split(":")[-1]
            if not code.isdecimal() or int(code) >= len(state["choices"]):
                return
            merchant = state["choices"][int(code)]
        updated = dict(state, merchant=merchant, editing=False)
        if not await _refresh_warning(updated, query.message.reply_text):
            return
        text, keyboard = _review(updated)
        await query.edit_message_text(text, reply_markup=keyboard)
        state.update(updated)
        return
    if (data == "rcpt:edit" and not editing) or (data == "rcpt:custom" and editing == "choices"):
        is_shop = data == "rcpt:custom"
        field, label = ("merchant", "구매처") if is_shop else ("items", "품목명")
        prompt = "" if query.message.chat.type == "private" else "이 메시지에 답장으로 "
        prompt += "새 구매처를 보내주세요." if is_shop else "새 품목명을 보내주세요.\n여러 품목은 한 번에 입력해 주세요. 예) 라임 3, 우유 2"
        await query.edit_message_text(
            _receipt_summary_text(state, prompt),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(f"기존 {label} 유지", callback_data="rcpt:keep")],
                [InlineKeyboardButton("❌ 전체 취소", callback_data="rcpt:cancel")],
            ]),
        )
        state["editing"] = field
        return
    if editing:
        return

    if data.startswith("rcpt:card:"):
        state["card"] = data.split(":", 2)[2]
        await query.edit_message_text(
            _receipt_summary_text(state, "목적을 선택해주세요 👇"),
            reply_markup=_receipt_purpose_keyboard(),
        )
        return

    if data == "rcpt:more":
        state["more"] = True
        await query.edit_message_reply_markup(reply_markup=_receipt_purpose_all_keyboard())
        return

    if data == "rcpt:back":
        state["more"] = False
        await query.edit_message_reply_markup(reply_markup=_receipt_purpose_keyboard())
        return

    if data.startswith("rcpt:purpose:"):
        code = data.split(":", 2)[2]
        if code.startswith("q"):
            state["purpose"] = expense_sheet.PURPOSE_QUICK[int(code[1:])]
        else:
            state["purpose"] = expense_sheet.PURPOSE_ALL[int(code[1:])]
        await _finalize_receipt(query, chat_id, state)
        return

    if data == "rcpt:confirm_dup" and state.get("confirm"):
        await _write_receipt_row(query, chat_id, state)
        return


def main():
    token = os.getenv("EXPENSE_BOT_TOKEN")
    if not token:
        raise RuntimeError("EXPENSE_BOT_TOKEN 환경변수가 설정되지 않았어요.")

    claude_client.check_model()
    expense_sheet.check_access(_now_kst().date())
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start_handler))
    app.add_handler(CommandHandler("help", start_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, item_handler))
    app.add_handler(CallbackQueryHandler(callback_handler, pattern=r"^rcpt:"))

    logger.info("직장용 봇 시작")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

