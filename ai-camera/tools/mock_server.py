#!/usr/bin/env python3
"""启动本地 Mock AI 后端，用于没有云服务器时的联调。

示例：
  python tools/mock_server.py --port 18080 --device-id cam-A101-01 --token dev-token
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ai_camera.mock_backend import MockAiBackend  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="本地 Mock AI 后端（仅开发）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--device-id", default="cam-A101-01")
    parser.add_argument("--token", default="dev-token")
    parser.add_argument("--classroom-id", type=int, default=4)
    parser.add_argument("--room-no", default="A101")
    parser.add_argument("--seat-count", type=int, default=96)
    args = parser.parse_args()

    server = MockAiBackend(
        device_id=args.device_id,
        device_token=args.token,
        classroom_id=args.classroom_id,
        room_no=args.room_no,
        seat_count=args.seat_count,
        host=args.host,
        port=args.port,
    ).start()
    print(f"Mock AI 后端：{server.base_url}")
    print(f"设备：{args.device_id}  教室：{args.room_no}({args.classroom_id})  座位：{args.seat_count}")
    print("按 Ctrl+C 停止。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        print(f"共收到 {len(server.records)} 条上报。")
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
