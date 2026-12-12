"""マイク入力 → 音声認識（faster-whisper, オフライン）。

- 録音: sounddevice で 16kHz モノラル。音量ベースの簡易 VAD で
  「話し始め〜話し終わり」を1発話として切り出す。
- 認識: faster-whisper。日本語か英語かを自動判定（その2つだけから選ぶ）。

必要: python -m pip install faster-whisper sounddevice numpy
初回はモデル (small で約 500MB) を Hugging Face からダウンロードする。
"""

from __future__ import annotations

import collections
import sys
import time
import types

import numpy as np

SAMPLE_RATE = 16000
BLOCK_SEC = 0.03

# 話題のヒント。命令文そのものを入れると、雑音から Whisper がその命令を
# 「聞き取った」ことにしてしまう危険があるので、命令を含まない説明に留める。
PROMPTS = {
    "ja": "スマートホームのカーテン操作についての短い指示。",
    "en": "A short instruction for smart home curtains.",
}

# Whisper が無音・雑音から作り出しがちな定型文
_HALLUCINATIONS = ["ご視聴ありがとうございました", "チャンネル登録", "thank you for watching",
                   "thanks for watching", "subscribe"]


class VoiceError(RuntimeError):
    pass


def _import_faster_whisper():
    """faster-whisper を読み込む。

    faster-whisper は音声「ファイル」の読み込み用に PyAV (av) を import するが、
    マイク入力では numpy 配列を直接渡すので av は使わない。Windows のアプリ制御
    ポリシー等で av の DLL が読み込めない環境では、代わりに空のモジュールを置いて
    import だけ通す（ファイル入力を使おうとした時だけエラーになる）。
    """
    try:
        import av  # noqa: F401
    except ImportError:
        sys.modules["av"] = types.ModuleType("av")
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise VoiceError(
            "音声操作には faster-whisper が必要です: "
            "python -m pip install faster-whisper sounddevice numpy"
        ) from e
    return WhisperModel


class Recorder:
    """マイクから1発話ぶんを録音する。"""

    def __init__(self, silence_sec: float = 0.8, max_sec: float = 8.0,
                 preroll_sec: float = 0.3, min_speech_sec: float = 0.25) -> None:
        try:
            import sounddevice  # noqa: F401
        except ImportError as e:
            raise VoiceError("マイク入力には sounddevice が必要です: python -m pip install sounddevice") from e
        self.silence_sec = silence_sec
        self.max_sec = max_sec
        self.preroll_sec = preroll_sec
        self.min_speech_sec = min_speech_sec
        self.noise_rms = 0.005

    def calibrate(self, sec: float = 0.6) -> None:
        """周囲の雑音レベルを測る（話さずに待ってもらう）。"""
        import sounddevice as sd

        audio = sd.rec(int(sec * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
        sd.wait()
        self.noise_rms = max(float(np.sqrt(np.mean(audio**2))), 0.002)

    @property
    def threshold(self) -> float:
        return max(self.noise_rms * 3.0, 0.01)

    def record(self, wait_sec: float | None = None) -> np.ndarray | None:
        """話し始めを待って1発話を録音する。wait_sec 内に話さなければ None。"""
        import sounddevice as sd

        block = int(BLOCK_SEC * SAMPLE_RATE)
        preroll = collections.deque(maxlen=int(self.preroll_sec / BLOCK_SEC))
        frames: list[np.ndarray] = []
        speaking = False
        speech_blocks = 0
        silent_blocks = 0
        started = time.monotonic()

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            blocksize=block) as stream:
            while True:
                data, _ = stream.read(block)
                chunk = data[:, 0].copy()
                loud = float(np.sqrt(np.mean(chunk**2))) > self.threshold

                if not speaking:
                    preroll.append(chunk)
                    if loud:
                        speaking = True
                        frames.extend(preroll)
                        speech_blocks = 1
                    elif wait_sec is not None and time.monotonic() - started > wait_sec:
                        return None
                    continue

                frames.append(chunk)
                if loud:
                    speech_blocks += 1
                    silent_blocks = 0
                else:
                    silent_blocks += 1
                too_long = len(frames) * BLOCK_SEC > self.max_sec
                if silent_blocks * BLOCK_SEC > self.silence_sec or too_long:
                    if speech_blocks * BLOCK_SEC < self.min_speech_sec:
                        # 咳・物音など短すぎる音は捨てて待ち直す
                        speaking, frames, speech_blocks, silent_blocks = False, [], 0, 0
                        preroll.clear()
                        continue
                    return np.concatenate(frames)


class Transcriber:
    def __init__(self, model_size: str = "small") -> None:
        WhisperModel = _import_faster_whisper()
        try:
            self._model = WhisperModel(model_size, device="cpu", compute_type="int8")
        except Exception as e:
            raise VoiceError(f"音声認識モデルを読み込めませんでした ({model_size}): {e}") from e

    def _run(self, audio: np.ndarray, lang: str | None):
        segments, info = self._model.transcribe(
            audio,
            language=lang,
            beam_size=1,
            condition_on_previous_text=False,
            initial_prompt=PROMPTS.get(lang or "", None),
            without_timestamps=True,
        )
        return "".join(s.text for s in segments).strip(), info

    def transcribe(self, audio: np.ndarray) -> tuple[str, str]:
        """(認識テキスト, 言語) を返す。日本語・英語以外と判定されたら近い方でやり直す。"""
        text, info = self._run(audio, None)  # 言語判定と認識を1回で
        lang = info.language
        if lang not in ("ja", "en"):
            probs = dict(info.all_language_probs or [])
            lang = "en" if probs.get("en", 0.0) > probs.get("ja", 0.0) else "ja"
            text, _ = self._run(audio, lang)
        if any(h in text.lower() for h in _HALLUCINATIONS):
            text = ""
        return text, lang
