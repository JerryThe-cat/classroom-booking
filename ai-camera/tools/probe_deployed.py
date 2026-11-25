#!/usr/bin/env python3
"""检查已部署后端的 AI 接口可达性与设备凭据。

无凭据时，预期返回 401；这能证明设备接口不是公开写入的。
有凭据时，预期返回教室、座位数和上报间隔。

示例：
  python tools/probe_deployed.py
  python tools/probe_deployed.py --device-id cam-A101-01 --token "$AI_CAMERA_DEVICE_TOKEN"
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ai_camera.api import BackendClient, DeviceAuthError  # noqa: E402


def get_json(url: str, timeout: float = 10.0) -> tuple[int, dict]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {"raw": body[:200]}
        return exc.code, payload


def main() -> int:
    parser = argparse.ArgumentParser(description="探测部署后端的 AI 设备接口")
    parser.add_argument("--backend-url", default="http://43.143.4.4")
    parser.add_argument("--device-id", default="")
    parser.add_argument("--token", default="")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    base = args.backend_url.rstrip("/")
    health_status, health = get_json(f"{base}/api/v1/health")
    result: dict = {
        "backend": base,
        "healthStatus": health_status,
        "health": health,
    }
    if args.device_id and args.token:
        client = BackendClient(base, args.device_id, args.token)
        try:
            config = client.get_config()
            result["configStatus"] = 200
            result["config"] = config.public_summary()
            result["conclusion"] = "设备凭据有效，AI 接口可用"
            exit_code = 0
        except DeviceAuthError as exc:
            result["configStatus"] = exc.status
            result["configError"] = exc.error_code
            result["conclusion"] = "设备凭据无效，请在服务器 .env 中开通设备"
            exit_code = 2
        except Exception as exc:  # noqa: BLE001
            result["configStatus"] = None
            result["configError"] = str(exc)
            result["conclusion"] = "AI 接口不可用"
            exit_code = 3
    else:
        # 不发送凭据，验证接口必须拒绝匿名写入。
        status, payload = get_json(f"{base}/api/v1/ai/config")
        result["anonymousConfigStatus"] = status
        result["anonymousConfigError"] = payload.get("errorCode")
        result["conclusion"] = (
            "匿名访问被拒绝（符合预期）" if status == 401 else "警告：匿名访问未被拒绝"
        )
        exit_code = 0 if status == 401 else 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"后端：{base}")
        print(f"健康检查：HTTP {health_status}  {health.get('data', {}).get('status', '')}")
        if "configStatus" in result:
            print(f"设备配置：HTTP {result['configStatus']}  {result.get('configError', '')}")
            if "config" in result:
                print(json.dumps(result["config"], ensure_ascii=False, indent=2))
        else:
            print(f"匿名访问 AI 配置：HTTP {result['anonymousConfigStatus']}  {result.get('anonymousConfigError', '')}")
        print(f"结论：{result['conclusion']}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
