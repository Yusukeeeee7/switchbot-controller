import pytest

from switchbot_controller.parser import Action, parse


@pytest.mark.parametrize(
    "text, expected",
    [
        # 日本語
        ("カーテンを閉めて", 0),
        ("カーテン閉める", 0),
        ("しめて", 0),
        ("カーテンを開けて", 100),
        ("あけて", 100),
        ("全開", 100),
        ("全閉", 0),
        ("半分開けて", 50),
        ("半分閉めて", 50),
        ("半分にして", 50),
        ("30%開けて", 30),
        ("３０％開けて", 30),
        ("30パーセント閉めて", 70),
        ("3割閉めて", 70),
        ("三割開けて", 30),
        ("七十%にして", 70),
        ("少し開けて", 20),
        ("ちょっと閉めて", 80),
        ("寝室のカーテンを開けてください、お願いします", 100),
        ("30%にします", 30),
        # 音声認識で出やすい同音異字
        ("カーテンを30%締めて", 70),
        ("カーテンを空けて", 100),
        # English
        ("close the curtain", 0),
        ("Close the curtains please", 0),
        ("shut it", 0),
        ("open the curtains", 100),
        ("OPEN", 100),
        ("open fully", 100),
        ("open halfway", 50),
        ("close half way", 50),
        ("half", 50),
        ("open 30%", 30),
        ("open 30 percent", 30),
        ("close thirty percent", 70),
        ("open thirty-five percent", 35),
        ("set it to 40%", 40),
        ("open to 60", 60),
        ("open a little", 20),
        ("close a bit", 80),
        ("open a quarter", 25),
        ("open three quarters", 75),
    ],
)
def test_set(text, expected):
    intent = parse(text)
    assert intent.action is Action.SET, text
    assert intent.open_percent == expected, text


@pytest.mark.parametrize(
    "text, action",
    [
        ("止めて", Action.PAUSE),
        ("ストップ", Action.PAUSE),
        ("stop", Action.PAUSE),
        ("wait", Action.PAUSE),
        ("今どれくらい開いてる？", Action.STATUS),
        ("状態", Action.STATUS),
        ("開いてる?", Action.STATUS),
        ("status", Action.STATUS),
        ("how open is it?", Action.STATUS),
        ("is the curtain open?", Action.STATUS),
        ("一覧", Action.LIST),
        ("list", Action.LIST),
        ("ヘルプ", Action.HELP),
        ("help", Action.HELP),
        ("終了", Action.QUIT),
        ("exit", Action.QUIT),
        ("q", Action.QUIT),
        ("こんにちは", Action.UNKNOWN),
        ("hello", Action.UNKNOWN),
        ("", Action.UNKNOWN),
    ],
)
def test_other_actions(text, action):
    assert parse(text).action is action


@pytest.mark.parametrize(
    "text, lang",
    [("カーテンを閉めて", "ja"), ("close the curtain", "en"), ("30%", "ja"), ("open 30%", "en")],
)
def test_lang(text, lang):
    assert parse(text).lang == lang
