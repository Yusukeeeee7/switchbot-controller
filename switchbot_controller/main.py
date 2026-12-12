"""対話型のカーテン操作 CLI（日本語・英語対応）。

    python -m switchbot_controller              # 対話モード
    python -m switchbot_controller 半分開けて    # 1回だけ実行
    python -m switchbot_controller open halfway # English works too
    python -m switchbot_controller --dry-run    # API を呼ばずに解釈結果だけ表示
    python -m switchbot_controller --ble        # トークンがあっても Bluetooth を使う
    python -m switchbot_controller --voice      # Enter を押して話す（文字入力も可）
    python -m switchbot_controller --listen     # ハンズフリー（話しかけるだけ）

トークン (.env) が無ければ自動で Bluetooth 直接操作になる。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .api import Device, SwitchBotError
from .backends import Backend, BleBackend, CloudBackend, CurtainStatus, parse_names
from .parser import Action, Intent, normalize, parse

HELP_TEXT = {
    "ja": """\
話しかけるように入力してください（英語でもOK）。例:
  カーテンを閉めて / カーテン開けて / 全開
  半分開けて / 30%開けて / 3割閉めて / 少し開けて
  止めて                 … 動作中のカーテンを止める
  今どれくらい開いてる？  … 現在の開き具合
  一覧                   … 登録されているカーテン
  寝室のカーテンを閉めて  … 名前を含めると対象を絞れる（無ければ全部）
  終了 / exit
""",
    "en": """\
Type naturally, in English or Japanese. Examples:
  close the curtains / open the curtains / open fully
  open halfway / open 30% / close thirty percent / open a little
  stop                     … stop a moving curtain
  how open is it?          … current position
  list                     … registered curtains
  close the bedroom curtain … include a device name to target it (otherwise all)
  exit / quit
""",
}

MSG = {
    "unknown": {"ja": "🤔 よく分かりませんでした。「ヘルプ」で使い方を表示します。",
                "en": "🤔 Sorry, I didn't get that. Type \"help\" for examples."},
    "no_curtain": {"ja": "カーテンが見つかりません。", "en": "No curtains found."},
    "no_target": {"ja": "操作できるカーテンがありません。", "en": "No curtain to control."},
    "group_child": {"ja": "（グループの子機）", "en": "(group member)"},
    "open_full": {"ja": "全開にします", "en": "Opening fully"},
    "close": {"ja": "閉めます", "en": "Closing"},
    "set": {"ja": "{p}% 開いた状態にします", "en": "Setting to {p}% open"},
    "pause": {"ja": "停止しました", "en": "Stopped"},
    "status": {"ja": "{p}% 開いています", "en": "{p}% open"},
    "status_unknown": {"ja": "開き具合不明", "en": "position unknown"},
    "moving": {"ja": "（動作中）", "en": " (moving)"},
    "battery": {"ja": "電池", "en": "battery"},
}


def t(key: str, lang: str, **kw) -> str:
    return MSG[key][lang].format(**kw)


def load_dotenv(path: Path) -> None:
    """KEY=VALUE 形式の .env を読み込む（既存の環境変数は上書きしない）。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def select_targets(intent: Intent, curtains: list[Device]) -> list[Device]:
    """入力文にデバイス名が含まれていればそれだけ、無ければ全カーテンを対象にする。"""
    named = [c for c in curtains if normalize(c.name) in intent.text]
    targets = named or curtains
    # 両開きグループは master にだけ命令すればよい
    return [c for c in targets if c.is_group_master]


def describe(intent: Intent) -> str:
    lang = intent.lang
    if intent.action is Action.SET:
        p = intent.open_percent
        if p == 100:
            return t("open_full", lang)
        if p == 0:
            return t("close", lang)
        return t("set", lang, p=p)
    if intent.action is Action.PAUSE:
        return t("pause", lang)
    return intent.action.value


def handle(intent: Intent, backend: Backend | None, curtains: list[Device]) -> bool:
    """1つの入力を処理する。終了なら False を返す。"""
    lang = intent.lang
    if intent.action is Action.QUIT:
        return False
    if intent.action is Action.HELP:
        print(HELP_TEXT[lang])
        return True
    if intent.action is Action.UNKNOWN:
        print(t("unknown", lang))
        return True
    if intent.action is Action.LIST and backend is not None:
        if not curtains:
            print(t("no_curtain", lang))
        for c in curtains:
            mark = "" if c.is_group_master else t("group_child", lang)
            print(f"  - {c.name} [{c.device_type}] {c.device_id} {mark}")
        return True

    if backend is None:  # dry-run
        extra = f" (open_percent={intent.open_percent})" if intent.open_percent is not None else ""
        print(f"[dry-run] {intent.action.value}: {describe(intent)}{extra}")
        return True

    targets = select_targets(intent, curtains)
    if not targets:
        print(t("no_target", lang))
        return True

    if intent.action is Action.STATUS:
        for c, st in backend.status(targets):
            if isinstance(st, CurtainStatus):
                moving = t("moving", lang) if st.moving else ""
                opened = (t("status", lang, p=st.open_percent) if st.open_percent is not None
                          else t("status_unknown", lang))
                print(f"  {c.name}: {opened}{moving}  {t('battery', lang)} {st.battery}%")
            else:
                print(f"⚠️  {c.name}: {st}")
        return True

    if intent.action is Action.PAUSE:
        results, icon = backend.pause(targets), "⏸ "
    else:
        results, icon = backend.set_open_percent(targets, intent.open_percent), "✅"
    for c, err in results:
        print(f"⚠️  {c.name}: {err}" if err else f"{icon} {c.name}: {describe(intent)}")
    return True


def make_backend(force_ble: bool) -> Backend:
    token = os.environ.get("SWITCHBOT_TOKEN", "")
    secret = os.environ.get("SWITCHBOT_SECRET", "")
    # .env.example をコピーしただけの仮の値はトークン無しとみなす
    has_token = token and secret and not token.startswith("your-")
    if has_token and not force_ble:
        return CloudBackend(token, secret)
    return BleBackend(names=parse_names(os.environ.get("SWITCHBOT_NAMES", "")))


def voice_loop(backend: Backend | None, curtains: list[Device], model: str,
               hands_free: bool) -> None:
    """マイクで話しかけて操作する。"""
    from .voice import Recorder, Transcriber, VoiceError

    try:
        print(f"🎙  音声認識モデル ({model}) を読み込み中… 初回はダウンロードに時間がかかります")
        transcriber = Transcriber(model)
        recorder = Recorder()
        print("🤫 周りの音を測っています。1秒ほど静かにしてください…")
        recorder.calibrate()
    except VoiceError as e:
        print(f"⚠️  {e}")
        return
    except Exception as e:  # マイクが無い・使用中など
        print(f"⚠️  マイクを開けませんでした / Could not open the microphone: {e}")
        return

    if hands_free:
        print("👂 話しかけてください（日本語 / English）。Ctrl+C で終了します。")
    else:
        print("Enter を押してから話してください。文字を打って Enter でも操作できます。")
        print("Press Enter, then speak. You can also type a command.  (exit / 終了)")

    while True:
        try:
            if not hands_free:
                line = input("🎙 > ")
                if line.strip():
                    if not handle(parse(line), backend, curtains):
                        return
                    continue
                print("   …聞いています / listening")
            audio = recorder.record(wait_sec=None if hands_free else 6.0)
            if audio is None:
                print("   （何も聞こえませんでした / didn't hear anything）")
                continue
            text, _ = transcriber.transcribe(audio)
        except (EOFError, KeyboardInterrupt):
            print()
            return

        if not text:
            continue
        intent = parse(text)
        if hands_free and intent.action is Action.UNKNOWN:
            # 会話やテレビの音には反応しない
            print(f"   （無視: {text}）")
            continue
        print(f"🗣  「{text}」")
        if not handle(intent, backend, curtains):
            return


def main(argv: list[str] | None = None) -> int:
    # Windows のコンソールでも絵文字・日本語を出せるように
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    ap = argparse.ArgumentParser(description="Control SwitchBot curtains in Japanese or English")
    ap.add_argument("command", nargs="*", help="1回だけ実行するコマンド / one-shot command")
    ap.add_argument("--ble", action="store_true",
                    help="トークンがあっても Bluetooth で直接操作 / force Bluetooth")
    ap.add_argument("--voice", action="store_true",
                    help="Enter を押して話す音声モード / push-to-talk voice mode")
    ap.add_argument("--listen", action="store_true",
                    help="ハンズフリー音声モード / hands-free voice mode")
    ap.add_argument("--model", default="base",
                    help="音声認識モデル tiny/base/small/medium (default: base)")
    ap.add_argument("--dry-run", action="store_true",
                    help="API を呼ばずに解釈結果だけ表示 / parse only, don't call the API")
    args = ap.parse_args(argv)

    load_dotenv(Path.cwd() / ".env")

    backend: Backend | None = None
    curtains: list[Device] = []
    if not args.dry_run:
        try:
            backend = make_backend(args.ble)
            if backend.name == "ble":
                print("📡 Bluetooth で近くのカーテンを探しています… / Scanning nearby curtains via Bluetooth…")
            curtains = backend.list_curtains()
        except SwitchBotError as e:
            print(f"⚠️  {e}")
            return 1

    if args.command:
        handle(parse(" ".join(args.command)), backend, curtains)
        return 0

    if backend:
        names = ", ".join(c.name for c in curtains if c.is_group_master) or "-"
        print(f"🪟 Curtains / カーテン: {names}")

    if args.voice or args.listen:
        voice_loop(backend, curtains, args.model, hands_free=args.listen)
        print("👋 Bye / 終了します")
        return 0

    print("何をしますか？ / What would you like to do?  (help / ヘルプ, exit / 終了)")
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not handle(parse(line), backend, curtains):
            break
    print("👋 Bye / 終了します")
    return 0


if __name__ == "__main__":
    sys.exit(main())
