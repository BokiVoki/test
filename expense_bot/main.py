"""직장용 봇 — 지금은 쿠팡 법인카드 영수증 정산 하나뿐, 이후 다른 직장 업무
기능이 계속 추가될 예정 (일정비서봇/인박스봇과는 독립된 세 번째 봇).

환경변수:
- EXPENSE_BOT_TOKEN   : @BotFather 로 새로 발급한 세 번째 봇 토큰
- TELEGRAM_USER_ID    : 본인만 사용하도록 제한 (다른 두 봇과 공유 가능)
- OPENAI_API_KEY      : 영수증 비전 인식용 (다른 봇들과 공유 가능)
- GOOGLE_CREDENTIALS_JSON : '2026 HG 사용 내역' 시트 쓰기용 서비스계정
  (Calendar·Archive에 이미 쓰는 그 계정을 재사용 — 이 시트에도 편집자로 공유해둬야 함)
- HG_EXPENSE_SHEET_ID : 선택, 기본값은 '2026 HG 사용 내역' 시트
"""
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

# chat_id → {date, amount, items, order_no, card, purpose} : 영수증 인식 뒤 카드/목적 선택 대기 중
_pending_receipt: dict[int, dict] = {}


def _now_kst() -> datetime:
    return datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)


def _auth(update: Update) -> bool:
    allowed = os.getenv("TELEGRAM_USER_ID", "")
    user_id = str(update.effective_user.id) if update.effective_user else ""
    if not allowed:
        return True  # 미설정 시 제한 없음 (초기 설정 단계)
    return user_id == allowed.strip()


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _auth(update):
        return
    await update.message.reply_text(
        "💼 **직장용 봇**\n\n"
        "지금은 이것 하나예요:\n"
        "📦 쿠팡 결제 확인 화면을 캡쳐해서 사진으로 보내면, 읽어서 "
        "'2026 HG 사용 내역' 시트에 바로 기입해드려요(카드·목적만 버튼으로 골라주시면 됨).\n\n"
        "앞으로 다른 직장 업무 기능도 여기에 추가될 예정이에요.",
        parse_mode="Markdown",
    )


# ── 쿠팡 법인카드 영수증 캡쳐 → 'HG 사용 내역' 시트 자동 기입 ──────────────

def _receipt_card_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{c} {info['buyer']} ({info['biz']})", callback_data=f"rcpt:card:{c}")]
        for c, info in expense_sheet.CARD_INFO.items()
    ]
    rows.append([InlineKeyboardButton("❌ 취소", callback_data="rcpt:cancel")])
    return InlineKeyboardMarkup(rows)


def _receipt_purpose_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(p, callback_data=f"rcpt:purpose:q{i}")]
            for i, p in enumerate(expense_sheet.PURPOSE_QUICK)]
    rows.append([InlineKeyboardButton("📂 더보기", callback_data="rcpt:more")])
    rows.append([InlineKeyboardButton("❌ 취소", callback_data="rcpt:cancel")])
    return InlineKeyboardMarkup(rows)


def _receipt_purpose_all_keyboard() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(p, callback_data=f"rcpt:purpose:a{i}")]
            for i, p in enumerate(expense_sheet.PURPOSE_ALL)]
    rows.append([InlineKeyboardButton("‹ 뒤로", callback_data="rcpt:back")])
    return InlineKeyboardMarkup(rows)


def _receipt_summary_text(state: dict, extra: str = "") -> str:
    lines = [
        "📦 **쿠팡 영수증 인식 완료**",
        f"날짜: {state.get('date') or '?'}",
        f"구매물품: {state.get('items') or '?'}",
        f"금액: {state.get('amount'):,}원" if state.get('amount') else "금액: ?",
    ]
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
    data = claude_client.extract_receipt(file_bytes, now_kst.strftime("%Y-%m-%d %H:%M"))
    del file_bytes  # 사진 원본은 분석에만 쓰고 더 안 들고 있음

    if not data.get("is_receipt"):
        await update.message.reply_text(
            "🤔 쿠팡 영수증으로 안 보여요. 결제 확인 화면이 잘 나오게 다시 캡쳐해서 보내주세요."
        )
        return
    if not data.get("date") or not data.get("amount"):
        await update.message.reply_text(
            "🤔 날짜나 금액을 읽지 못했어요. 더 선명하게 캡쳐해서 다시 보내주세요."
        )
        return

    _pending_receipt[chat_id] = {
        "date": data["date"],
        "amount": int(data["amount"]),
        "items": data.get("items_summary") or "",
        "order_no": data.get("order_no") or "",
        "card": None,
        "purpose": None,
    }
    await update.message.reply_text(
        _receipt_summary_text(_pending_receipt[chat_id], "카드를 선택해주세요 👇"),
        parse_mode="Markdown",
        reply_markup=_receipt_card_keyboard(),
    )


async def _finalize_receipt(query, chat_id: int, state: dict):
    """카드+목적이 다 정해진 뒤 — 중복 의심 건이면 한 번 더 확인받고, 아니면 바로 기입."""
    try:
        d = datetime.strptime(state["date"], "%Y-%m-%d").date()
        ws = expense_sheet.get_worksheet(d)
        last_row = expense_sheet.find_next_row(ws)
        dup = expense_sheet.find_possible_duplicate(ws, last_row, state["date"], state["amount"])
    except Exception as e:
        _pending_receipt.pop(chat_id, None)
        await query.edit_message_text(f"❌ 시트 확인 중 오류가 났어요: {e}")
        return

    if dup:
        await query.edit_message_text(
            _receipt_summary_text(
                state,
                f"⚠️ {dup['row']}행에 같은 날짜·금액의 쿠팡 내역이 이미 있어요\n"
                f"(기존: {dup['item'] or '?'})\n\n그래도 추가할까요?",
            ),
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ 그래도 추가", callback_data="rcpt:confirm_dup"),
                 InlineKeyboardButton("❌ 취소", callback_data="rcpt:cancel")],
            ]),
        )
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
            purpose=state["purpose"], amount=state["amount"], order_no=state["order_no"],
        )
    except Exception as e:
        await query.edit_message_text(f"❌ 시트 입력 중 오류가 났어요: {e}")
        return
    finally:
        _pending_receipt.pop(chat_id, None)

    info = expense_sheet.CARD_INFO[state["card"]]
    gid = ws.id
    await query.edit_message_text(
        "✅ **쿠팡 영수증 입력 완료**\n"
        f"{expense_sheet.month_tab_name(d)} 탭 {row}행\n"
        f"날짜: {state['date']}\n"
        f"카드: {info['label']} · 사업장: {info['biz']} · 구매자: {info['buyer']}\n"
        f"구매물품: {state['items']}\n"
        f"목적: {state['purpose']}\n"
        f"금액: {state['amount']:,}원\n\n"
        f"[시트에서 보기]({expense_sheet.spreadsheet_url(gid)})",
        parse_mode="Markdown",
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    chat_id = query.message.chat_id
    state = _pending_receipt.get(chat_id)

    if data == "rcpt:cancel":
        _pending_receipt.pop(chat_id, None)
        await query.edit_message_text("❌ 취소했어요.")
        return

    if state is None:
        await query.answer("세션이 만료됐어요. 영수증 사진을 다시 보내주세요.", show_alert=True)
        return

    if data.startswith("rcpt:card:"):
        state["card"] = data.split(":", 2)[2]
        await query.edit_message_text(
            _receipt_summary_text(state, "목적을 선택해주세요 👇"),
            parse_mode="Markdown",
            reply_markup=_receipt_purpose_keyboard(),
        )
        return

    if data == "rcpt:more":
        await query.edit_message_reply_markup(reply_markup=_receipt_purpose_all_keyboard())
        return

    if data == "rcpt:back":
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

    if data == "rcpt:confirm_dup":
        await _write_receipt_row(query, chat_id, state)
        return


def main():
    token = os.getenv("EXPENSE_BOT_TOKEN")
    if not token:
        raise RuntimeError("EXPENSE_BOT_TOKEN 환경변수가 설정되지 않았어요.")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start_handler))
    app.add_handler(CommandHandler("help", start_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(CallbackQueryHandler(callback_handler, pattern=r"^rcpt:"))

    logger.info("직장용 봇 시작")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
