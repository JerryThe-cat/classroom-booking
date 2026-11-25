import json
import unittest
from pathlib import Path

from ai_camera.settings import SettingsError, load_settings, sanitize_source_label
from support import cleanup, temp_dir


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir()
        self.addCleanup(cleanup, self.tmp)

    def test_defaults(self) -> None:
        settings = load_settings(
            env={"AI_CAMERA_DEVICE_ID": "cam-1", "AI_CAMERA_DEVICE_TOKEN": "secret-token"},
            cwd=self.tmp,
        )
        self.assertEqual(settings.backend_url, "http://43.143.4.4")
        self.assertEqual(settings.detector, "onnx")
        self.assertEqual(settings.source_mode, "REAL")
        self.assertEqual(settings.person_classes, (0,))

    def test_precedence_config_env_cli(self) -> None:
        config = self.tmp / "config.json"
        config.write_text(
            json.dumps(
                {
                    "backend_url": "http://from-config",
                    "device_id": "config-device",
                    "inference_interval_seconds": 3,
                    "preview": False,
                }
            ),
            encoding="utf-8",
        )
        settings = load_settings(
            config,
            env={
                "AI_CAMERA_DEVICE_ID": "env-device",
                "AI_CAMERA_DEVICE_TOKEN": "env-token",
                "AI_CAMERA_INFERENCE_INTERVAL_SECONDS": "4",
            },
            overrides={"inference_interval_seconds": 5, "preview": True},
        )
        self.assertEqual(settings.backend_url, "http://from-config")
        self.assertEqual(settings.device_id, "env-device")
        self.assertEqual(settings.inference_interval_seconds, 5.0)
        self.assertTrue(settings.preview)

    def test_dotenv_is_loaded(self) -> None:
        (self.tmp / ".env").write_text(
            "AI_CAMERA_DEVICE_ID=cam-dotenv\nAI_CAMERA_DEVICE_TOKEN='dotenv-token'\n",
            encoding="utf-8",
        )
        settings = load_settings(env={}, cwd=self.tmp)
        self.assertEqual(settings.device_id, "cam-dotenv")
        self.assertEqual(settings.device_token, "dotenv-token")

    def test_missing_credentials(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(env={}, cwd=self.tmp)
        settings = load_settings(env={}, cwd=self.tmp, require_credentials=False)
        self.assertEqual(settings.device_token, "")

    def test_token_not_in_repr_or_summary(self) -> None:
        settings = load_settings(
            env={"AI_CAMERA_DEVICE_ID": "cam-1", "AI_CAMERA_DEVICE_TOKEN": "top-secret-token"},
            cwd=self.tmp,
        )
        self.assertNotIn("top-secret-token", repr(settings))
        self.assertNotIn("top-secret-token", json.dumps(settings.public_summary()))

    def test_invalid_source_mode(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(
                env={
                    "AI_CAMERA_DEVICE_ID": "cam-1",
                    "AI_CAMERA_DEVICE_TOKEN": "token",
                    "AI_CAMERA_SOURCE_MODE": "FAKE",
                },
                cwd=self.tmp,
            )

    def test_rtsp_credentials_are_masked(self) -> None:
        masked = sanitize_source_label("rtsp://user:pass@10.0.0.2/live")
        self.assertNotIn("user", masked)
        self.assertNotIn("pass", masked)
        self.assertIn("10.0.0.2", masked)


if __name__ == "__main__":
    unittest.main()
