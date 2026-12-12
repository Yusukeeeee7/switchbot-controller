"""カーテンを動かす経路（バックエンド）。

- CloudBackend: SwitchBot Open API（トークン必要・ハブ経由）
- BleBackend:   PC の Bluetooth から直接（トークン不要・電波の届く範囲）

どちらも開き具合は 0=全閉, 100=全開 で扱う。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from dataclasses import dataclass
from typing import Protocol

from .api import Device, SwitchBotClient, SwitchBotError


@dataclass
class CurtainStatus:
    open_percent: int | None
    moving: bool
    battery: int | None


# 操作結果: (デバイス, エラーメッセージ or None)
Result = list[tuple[Device, str | None]]


class Backend(Protocol):
    name: str

    def list_curtains(self) -> list[Device]: ...
    def set_open_percent(self, devices: list[Device], open_percent: int) -> Result: ...
    def pause(self, devices: list[Device]) -> Result: ...
    def status(self, devices: list[Device]) -> list[tuple[Device, CurtainStatus | str]]: ...


# ---------------------------------------------------------------------------
class CloudBackend:
    name = "cloud"

    def __init__(self, token: str, secret: str) -> None:
        self._client = SwitchBotClient(token, secret)

    def list_curtains(self) -> list[Device]:
        return [d for d in self._client.list_devices() if d.is_curtain]

    def _each(self, devices: list[Device], fn) -> Result:
        results: Result = []
        for d in devices:
            try:
                fn(d)
                results.append((d, None))
            except SwitchBotError as e:
                results.append((d, str(e)))
        return results

    def set_open_percent(self, devices: list[Device], open_percent: int) -> Result:
        return self._each(devices, lambda d: self._client.curtain_set_open_percent(d.device_id, open_percent))

    def pause(self, devices: list[Device]) -> Result:
        return self._each(devices, lambda d: self._client.curtain_pause(d.device_id))

    def status(self, devices: list[Device]):
        out = []
        for d in devices:
            try:
                st = self._client.get_status(d.device_id)
                pos = st.get("slidePosition")  # 0=全開, 100=全閉
                out.append((d, CurtainStatus(
                    open_percent=100 - pos if pos is not None else None,
                    moving=bool(st.get("moving")),
                    battery=st.get("battery"),
                )))
            except SwitchBotError as e:
                out.append((d, str(e)))
        return out


# ---------------------------------------------------------------------------
class BleBackend:
    """Bluetooth LE で直接操作する。PySwitchbot が必要。"""

    name = "ble"
    CURTAIN_MODELS = {"WoCurtain", "WoCurtain3"}

    def __init__(self, names: dict[str, str] | None = None, scan_timeout: float = 5.0) -> None:
        try:
            import switchbot  # noqa: F401
        except ImportError as e:
            raise SwitchBotError(
                "Bluetooth で操作するには PySwitchbot が必要です: python -m pip install PySwitchbot"
            ) from e
        self._names = {k.upper(): v for k, v in (names or {}).items()}
        self._scan_timeout = scan_timeout
        self._curtains: dict[str, object] = {}  # address -> SwitchbotCurtain
        self._adv: dict[str, object] = {}       # address -> 最新の SwitchBotAdvertisement

        # Bluetooth の処理は専用スレッドのイベントループで動かす。
        # Windows では マイク (PortAudio) などがメインスレッドの COM を STA で初期化
        # してしまい、そのスレッドでは WinRT の Bluetooth 応答が届かず固まるため。
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="ble", daemon=True)
        self._thread.start()

    def _run(self, coro, timeout: float = 60.0):
        """専用スレッドでコルーチンを実行し、結果を待つ（固まらないようタイムアウト付き）。"""
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout)
        except concurrent.futures.TimeoutError as e:
            future.cancel()
            raise SwitchBotError(
                f"{timeout:.0f}秒待っても応答がありません / no response in {timeout:.0f}s"
            ) from e

    async def _scan(self) -> dict[str, object]:
        from switchbot import GetSwitchbotDevices

        found = await GetSwitchbotDevices().discover(scan_timeout=self._scan_timeout)
        return {
            addr.upper(): adv for addr, adv in found.items()
            if str(adv.data.get("modelName")) in self.CURTAIN_MODELS
        }

    def _display_name(self, address: str) -> str:
        return self._names.get(address, f"Curtain-{address.replace(':', '')[-4:]}")

    async def _scan_and_build(self) -> None:
        from switchbot import SwitchbotCurtain

        self._adv = await self._scan()
        # PySwitchbot のオブジェクトもイベントループのスレッド内で作る
        self._curtains = {}
        for addr, adv in self._adv.items():
            curtain = SwitchbotCurtain(device=adv.device, reverse_mode=True)  # 100=全開
            curtain.update_from_advertisement(adv)
            self._curtains[addr] = curtain

    def list_curtains(self) -> list[Device]:
        try:
            self._run(self._scan_and_build())
        except Exception as e:  # bleak は OS ごとに色々な例外を投げる
            raise SwitchBotError(f"Bluetooth スキャンに失敗しました: {e}") from e
        return [
            Device(device_id=addr, name=self._display_name(addr),
                   device_type=str(adv.data.get("modelName")))
            for addr, adv in sorted(self._adv.items())
        ]

    async def _gather(self, devices: list[Device], make_coro) -> Result:
        """全カーテンへ同時に命令する（両開きが揃って動くように）。"""
        async def one(d: Device):
            try:
                ok = await make_coro(self._curtains[d.device_id])
                return d, None if ok is not False else "コマンドが失敗しました / command failed"
            except Exception as e:
                return d, f"{type(e).__name__}: {e}"

        return list(await asyncio.gather(*(one(d) for d in devices)))

    def _command(self, devices: list[Device], make_coro) -> Result:
        try:
            return self._run(self._gather(devices, make_coro))
        except SwitchBotError as e:
            return [(d, str(e)) for d in devices]

    def set_open_percent(self, devices: list[Device], open_percent: int) -> Result:
        p = max(0, min(100, open_percent))
        return self._command(devices, lambda c: c.set_position(p))

    def pause(self, devices: list[Device]) -> Result:
        return self._command(devices, lambda c: c.stop())

    def status(self, devices: list[Device]):
        # 接続せず、アドバタイズ（周囲に流れている状態情報）を取り直して読む
        try:
            self._adv.update(self._run(self._scan()))
        except Exception as e:
            return [(d, f"Bluetooth スキャンに失敗しました: {e}") for d in devices]
        out = []
        for d in devices:
            adv = self._adv.get(d.device_id)
            if adv is None:
                out.append((d, "見つかりません / not found"))
                continue
            data = adv.data.get("data", {})
            out.append((d, CurtainStatus(
                open_percent=data.get("position"),
                moving=bool(data.get("inMotion")),
                battery=data.get("battery"),
            )))
        return out


def parse_names(raw: str) -> dict[str, str]:
    """"AA:BB:..=左,CC:DD:..=右" を辞書にする。"""
    names = {}
    for part in raw.split(","):
        if "=" in part:
            addr, _, name = part.partition("=")
            names[addr.strip().upper()] = name.strip()
    return names
