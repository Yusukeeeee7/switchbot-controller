"""SwitchBot Open API v1.1 の薄いクライアント（標準ライブラリのみ）。

公式ドキュメント: https://github.com/OpenWonderLabs/SwitchBotAPI
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any

API_BASE = "https://api.switch-bot.com/v1.1"

CURTAIN_TYPES = {"Curtain", "Curtain3", "Curtain 3"}


class SwitchBotError(RuntimeError):
    pass


@dataclass
class Device:
    device_id: str
    name: str
    device_type: str
    hub_id: str | None = None
    is_group_master: bool = True

    @property
    def is_curtain(self) -> bool:
        return self.device_type in CURTAIN_TYPES


class SwitchBotClient:
    def __init__(self, token: str, secret: str, timeout: float = 10.0) -> None:
        if not token or not secret:
            raise SwitchBotError("SWITCHBOT_TOKEN と SWITCHBOT_SECRET を設定してください。")
        self._token = token
        self._secret = secret.encode("utf-8")
        self._timeout = timeout

    # --- 認証ヘッダー -------------------------------------------------
    def _headers(self) -> dict[str, str]:
        t = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        string_to_sign = f"{self._token}{t}{nonce}".encode("utf-8")
        sign = base64.b64encode(
            hmac.new(self._secret, string_to_sign, hashlib.sha256).digest()
        ).decode("utf-8")
        return {
            "Authorization": self._token,
            "sign": sign,
            "t": t,
            "nonce": nonce,
            "Content-Type": "application/json; charset=utf8",
        }

    def _request(self, method: str, path: str, body: dict | None = None) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            API_BASE + path, data=data, method=method, headers=self._headers()
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as res:
                payload = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise SwitchBotError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')}") from e
        except urllib.error.URLError as e:
            raise SwitchBotError(f"通信エラー: {e.reason}") from e

        if payload.get("statusCode") != 100:
            raise SwitchBotError(
                f"APIエラー (statusCode={payload.get('statusCode')}): {payload.get('message')}"
            )
        return payload.get("body")

    # --- 公開メソッド -------------------------------------------------
    def list_devices(self) -> list[Device]:
        body = self._request("GET", "/devices")
        devices = []
        for d in body.get("deviceList", []):
            devices.append(
                Device(
                    device_id=d["deviceId"],
                    name=d.get("deviceName", d["deviceId"]),
                    device_type=d.get("deviceType", ""),
                    hub_id=d.get("hubDeviceId"),
                    # 両開きカーテンはグループ化され、master 側にだけ命令すればよい
                    is_group_master=d.get("master", True),
                )
            )
        return devices

    def get_status(self, device_id: str) -> dict:
        return self._request("GET", f"/devices/{device_id}/status")

    def send_command(self, device_id: str, command: str, parameter: str = "default") -> Any:
        return self._request(
            "POST",
            f"/devices/{device_id}/commands",
            {"command": command, "parameter": parameter, "commandType": "command"},
        )

    # --- カーテン用ヘルパー -------------------------------------------
    def curtain_set_open_percent(self, device_id: str, open_percent: int) -> None:
        """開き具合 (0=全閉, 100=全開) を指定する。

        SwitchBot の position は 0=全開, 100=全閉 なので反転して送る。
        """
        open_percent = max(0, min(100, open_percent))
        position = 100 - open_percent
        self.send_command(device_id, "setPosition", f"0,ff,{position}")

    def curtain_pause(self, device_id: str) -> None:
        self.send_command(device_id, "pause")
