"""日本語・英語の自然文からカーテン操作の意図を読み取るルールベースのパーサー。

例 (日本語):
    「カーテンを閉めて」       -> 開き具合 0%
    「カーテン開けて」         -> 開き具合 100%
    「半分開けて」/「半分にして」 -> 開き具合 50%
    「30%開けて」             -> 開き具合 30%
    「3割閉めて」             -> 開き具合 70% (3割だけ閉じた状態)
    「少し開けて」             -> 開き具合 20%
    「止めて」                -> 一時停止
    「今どれくらい開いてる？」  -> 状態確認

例 (English):
    "close the curtain"          -> 0% open
    "open the curtains"          -> 100% open
    "open halfway" / "half"      -> 50% open
    "open 30%" / "open thirty percent" -> 30% open
    "close a little"             -> 80% open
    "stop"                       -> pause
    "how open is it?" / "status" -> status

「X% 開けて / open X%」は X% 開いた状態、「X% 閉めて / close X%」は X% 閉じた状態
(= 100-X% 開き) と解釈する。動詞なしで「50%にして / set to 50%」は開き具合として扱う。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum


class Action(Enum):
    SET = "set"          # 開き具合を指定 (open_percent を使う)
    PAUSE = "pause"
    STATUS = "status"
    LIST = "list"
    HELP = "help"
    QUIT = "quit"
    UNKNOWN = "unknown"


@dataclass
class Intent:
    action: Action
    open_percent: int | None = None  # 0=全閉, 100=全開
    text: str = ""                   # 正規化済みの入力 (対象デバイス名のマッチングに使う)
    lang: str = "ja"                 # "ja" or "en"（返答の言語）


# 「少し / a little」の量
SMALL_AMOUNT = 20

# 音声認識では同音の「空けて」「締めて」になることがあるので含める
_OPEN_WORDS = ["開け", "開い", "開く", "開き", "開放", "開", "空け", "あけ", "ひら", "オープン",
               "open", "raise", "draw back", "pull back"]
# 「しま」単体は「〜します」に誤反応するので活用形で持つ
_CLOSE_WORDS = ["閉め", "閉じ", "閉ま", "閉", "締め", "締ま", "しめ", "しまっ", "しまる", "しまれ", "とじ",
                "クローズ", "close", "shut", "lower"]
_PAUSE_WORDS = ["止め", "止ま", "とめ", "とま", "ストップ", "停止", "ちょっと待", "待って",
                "stop", "pause", "halt", "wait", "freeze"]
_STATUS_WORDS = ["状態", "ステータス", "どれくらい", "どのくらい", "何%", "なん%", "今どう",
                 "status", "state", "current position", "what position", "how open", "how much", "how far", "how closed"]
_LIST_WORDS = ["一覧", "デバイス", "リスト", "list", "devices", "show curtains"]
_HELP_WORDS = ["ヘルプ", "使い方", "help", "?"]
_QUIT_WORDS = ["終了", "おわり", "終わり", "やめる", "exit", "quit", "bye", "goodbye", "q"]

_HALF_WORDS = ["半分", "はんぶん", "半開", "半", "half", "halfway", "midway", "middle"]
_SMALL_WORDS = ["少し", "すこし", "ちょっと", "ちょい", "ちょびっと", "わずか",
                "a little", "a bit", "slightly", "a tad", "little", "bit"]
_FULL_WORDS = ["全部", "ぜんぶ", "全開", "全閉", "完全", "すべて", "全て", "めいっぱい", "目一杯",
               "fully", "all the way", "completely", "entirely", "wide"]

_KANJI_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                 "六": 6, "七": 7, "八": 8, "九": 9}

_EN_ONES = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
            "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
            "seventeen": 17, "eighteen": 18, "nineteen": 19}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
            "seventy": 70, "eighty": 80, "ninety": 90}


def _kanji_to_int(s: str) -> int | None:
    """「三十」「百」「七」程度の漢数字を整数にする。"""
    if not s:
        return None
    if s == "百":
        return 100
    total = 0
    if "十" in s:
        tens, _, ones = s.partition("十")
        total += (_KANJI_DIGITS.get(tens, 0) if tens else 1) * 10
        s = ones
    if s:
        if len(s) == 1 and s in _KANJI_DIGITS:
            total += _KANJI_DIGITS[s]
        else:
            return None
    return total


def _english_numbers_to_digits(text: str) -> str:
    """"thirty five percent" -> "35 percent" のように英語の数詞を数字にする。"""
    tokens = re.split(r"(\s+|-)", text)
    out: list[str] = []
    pending: int | None = None  # 十の位を保留 ("thirty" の後に "five" が来るか)

    def flush() -> None:
        nonlocal pending
        if pending is not None:
            out.append(str(pending))
            pending = None

    for tok in tokens:
        if tok in _EN_TENS:
            flush()
            pending = _EN_TENS[tok]
        elif tok in _EN_ONES:
            if pending is not None and _EN_ONES[tok] < 10:
                pending += _EN_ONES[tok]
                flush()
            else:
                flush()
                out.append(str(_EN_ONES[tok]))
        elif tok in ("hundred", "a hundred"):
            flush()
            out.append("100")
        elif pending is not None and (tok.isspace() or tok == "-"):
            continue  # "thirty five" / "thirty-five" の間の区切り
        else:
            flush()
            out.append(tok)
    flush()
    return "".join(out)


_NUM = r"(\d{1,3}|[〇零一二三四五六七八九十百]{1,3})"
_PERCENT_RE = re.compile(_NUM + r"\s*(?:%|パーセント|ぱーせんと|percent|per cent|pct)")
_WARI_RE = re.compile(_NUM + r"\s*割")
# "open to 30" / "set it to 30" のように % が無い英語表現
_EN_TO_NUM_RE = re.compile(r"\bto\s+(\d{1,3})\b")
_JA_CHARS_RE = re.compile(r"[぀-ヿ一-鿿]")


def _to_int(s: str) -> int | None:
    return int(s) if s.isdigit() else _kanji_to_int(s)


def normalize(text: str) -> str:
    # 全角英数字・％ を半角へ、英字は小文字へ
    return unicodedata.normalize("NFKC", text).strip().lower()


def detect_lang(text: str) -> str:
    """日本語の文字が含まれていれば ja、英字だけなら en。"""
    if _JA_CHARS_RE.search(text):
        return "ja"
    return "en" if re.search(r"[a-z]", text) else "ja"


def _contains(text: str, word: str) -> bool:
    # 英単語は単語境界で判定 ("bit" が "orbit" に当たらないように)
    if word.isascii() and word[0].isalpha():
        return re.search(r"\b" + re.escape(word) + r"\b", text) is not None
    return word in text


def _any(text: str, words: list[str]) -> bool:
    return any(_contains(text, w) for w in words)


def _find_first(text: str, words: list[str]) -> int:
    positions = []
    for w in words:
        if w.isascii() and w[0].isalpha():
            # "opened" "closing" なども拾えるよう前側だけ単語境界
            if m := re.search(r"\b" + re.escape(w), text):
                positions.append(m.start())
        elif w in text:
            positions.append(text.find(w))
    return min(positions) if positions else -1


def _extract_amount(text: str) -> int | None:
    """文中の量 (0〜100) を取り出す。見つからなければ None。"""
    if m := _PERCENT_RE.search(text):
        v = _to_int(m.group(1))
        if v is not None:
            return max(0, min(100, v))
    if m := _WARI_RE.search(text):
        v = _to_int(m.group(1))
        if v is not None:
            return max(0, min(100, v * 10))
    if m := _EN_TO_NUM_RE.search(text):
        return max(0, min(100, int(m.group(1))))
    # 数詞は先に数字化されているので "three quarters" は "3 quarters" になっている
    if re.search(r"\b3[\s-]?quarters?\b", text):
        return 75
    if _any(text, ["a quarter", "quarter"]):
        return 25
    if _any(text, _HALF_WORDS):
        return 50
    if _any(text, _SMALL_WORDS):
        return SMALL_AMOUNT
    if _any(text, _FULL_WORDS):
        return 100
    return None


def parse(raw: str) -> Intent:
    text = normalize(raw)
    lang = detect_lang(text)
    if lang == "en":
        text = _english_numbers_to_digits(text)

    def intent(action: Action, open_percent: int | None = None) -> Intent:
        return Intent(action, open_percent, text, lang)

    if not text:
        return intent(Action.UNKNOWN)

    if text.rstrip("!.") in _QUIT_WORDS:
        return intent(Action.QUIT)
    if text in _HELP_WORDS or _any(text, _HELP_WORDS[:3]):
        return intent(Action.HELP)
    if _any(text, _LIST_WORDS):
        return intent(Action.LIST)
    is_question = text.endswith("?")
    if _any(text, _STATUS_WORDS) or (
        is_question and (
            "開いて" in text or "閉まって" in text
            or re.match(r"(is|are)\b.*\b(open|closed)\b", text) is not None
        )
    ):
        return intent(Action.STATUS)
    if _any(text, _PAUSE_WORDS):
        return intent(Action.PAUSE)

    amount = _extract_amount(text)

    # 「全開」「全閉」は単独で意味が決まる
    if "全開" in text:
        return intent(Action.SET, 100)
    if "全閉" in text:
        return intent(Action.SET, 0)

    open_pos = _find_first(text, _OPEN_WORDS)
    close_pos = _find_first(text, _CLOSE_WORDS)

    if open_pos == -1 and close_pos == -1:
        # 動詞がない: 「50%にして」「半分で」「set to 50%」は開き具合として扱う
        if amount is not None and amount != SMALL_AMOUNT:
            return intent(Action.SET, amount)
        return intent(Action.UNKNOWN)

    # 両方含まれる場合は先に出てきた方を採用
    is_open = close_pos == -1 or (open_pos != -1 and open_pos < close_pos)

    if amount is None:
        amount = 100
    return intent(Action.SET, amount if is_open else 100 - amount)
