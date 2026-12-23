"""机密设置项的加解密：库里只有密文，明文只活在内存里。"""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from project_harness import secrets
from project_harness.bridge import Api
from project_harness.storage import Store

TOKEN = "9f3a1c7d-todoist-secret-token"


class SecretsTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / "app.db"

    def test_ciphertext_does_not_contain_the_plaintext(self):
        sealed = secrets.seal(TOKEN, self.db)
        self.assertTrue(sealed.startswith(secrets.PREFIX_AES))
        self.assertNotIn(TOKEN, sealed)
        self.assertEqual(secrets.open_secret(sealed, self.db), TOKEN)

    def test_the_same_text_seals_differently_each_time(self):
        first = secrets.seal(TOKEN, self.db)
        second = secrets.seal(TOKEN, self.db)
        self.assertNotEqual(first, second)  # 每次换 nonce
        self.assertEqual(secrets.open_secret(first, self.db), TOKEN)
        self.assertEqual(secrets.open_secret(second, self.db), TOKEN)

    def test_key_file_sits_next_to_the_database(self):
        key = secrets.load_key(self.db)
        self.assertEqual(len(key), 32)
        path = secrets.key_path(self.db)
        self.assertEqual(path.parent, self.dir)
        self.assertEqual(path.read_bytes(), key)

    def test_env_key_unlocks_the_ciphertext_on_another_machine(self):
        sealed = secrets.seal(TOKEN, self.db)
        other = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        # 换一个目录（等于换一台机器）：没有密钥文件，靠环境变量里的同一把密钥解开
        with mock.patch.dict(os.environ, {secrets.KEY_ENV: secrets.load_key(self.db).hex()}):
            self.assertEqual(secrets.open_secret(sealed, other / "x.db"), TOKEN)
        # 口令形式也行：同样的文本经过 SHA-256，等价于给一把新密钥
        with mock.patch.dict(os.environ, {secrets.KEY_ENV: "my passphrase"}):
            keeper = secrets.seal(TOKEN, other / "y.db")
            self.assertEqual(secrets.open_secret(keeper, other / "y.db"), TOKEN)

    def test_wrong_key_cannot_open_it(self):
        sealed = secrets.seal(TOKEN, self.db)
        other = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        with self.assertRaises(secrets.SecretError):
            secrets.open_secret(sealed, other / "other.db")

    def test_tampered_ciphertext_is_rejected(self):
        sealed = secrets.seal(TOKEN, self.db)
        broken = sealed[:-4] + ("AAAA" if not sealed.endswith("AAAA") else "BBBB")
        with self.assertRaises(secrets.SecretError):
            secrets.open_secret(broken, self.db)
        self.assertTrue(secrets.last_error())  # 留了原因，界面可以解释 token 为什么没了

    def test_legacy_plaintext_passes_through(self):
        self.assertEqual(secrets.open_secret(TOKEN, self.db), TOKEN)
        self.assertFalse(secrets.is_sealed(TOKEN))

    def test_empty_value_stays_empty(self):
        self.assertEqual(secrets.seal("", self.db), "")

    @unittest.skipUnless(sys.platform == "win32", "DPAPI 只在 Windows 上")
    def test_dpapi_round_trip(self):
        # 没装 cryptography 的机器走这条路：密钥由 Windows 账户托管
        with mock.patch.object(secrets, "HAS_AES", False):
            sealed = secrets.seal(TOKEN, self.db)
            self.assertTrue(sealed.startswith(secrets.PREFIX_DPAPI))
            self.assertNotIn(TOKEN, sealed)
            self.assertEqual(secrets.open_secret(sealed, self.db), TOKEN)
            self.assertEqual(secrets.method(), "dpapi")


class StorageEncryptionTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = Store(self.dir / "store.db")
        self.addCleanup(self.store.close)

    def raw_settings(self):
        conn = sqlite3.connect(self.store.db_path)
        try:
            return dict(conn.execute("SELECT key, value FROM settings"))
        finally:
            conn.close()

    def test_secret_setting_is_ciphertext_in_the_file(self):
        self.store.set_setting("todoist_token", TOKEN)
        raw = self.raw_settings()["todoist_token"]
        self.assertTrue(secrets.is_sealed(raw))
        self.assertNotIn(TOKEN, raw)

    def test_store_hands_back_the_plaintext(self):
        self.store.set_setting("todoist_token", TOKEN)
        self.assertEqual(self.store.get_settings()["todoist_token"], TOKEN)

    def test_ordinary_settings_stay_readable(self):
        self.store.set_setting("theme", "dark")
        self.assertEqual(self.raw_settings()["theme"], "dark")

    def test_empty_value_removes_the_row(self):
        self.store.set_setting("todoist_token", TOKEN)
        self.store.set_setting("todoist_token", "")
        self.assertNotIn("todoist_token", self.raw_settings())

    def test_broken_ciphertext_is_treated_as_unset(self):
        self.store.set_setting("todoist_token", TOKEN)
        conn = sqlite3.connect(self.store.db_path)
        try:
            conn.execute("UPDATE settings SET value = ? WHERE key = 'todoist_token'",
                         (secrets.PREFIX_AES + "AAAA",))
            conn.commit()
        finally:
            conn.close()
        # 一项设置坏了不能让整个应用打不开：当作没设过，用户重填一次即可
        self.assertNotIn("todoist_token", self.store.get_settings())


class BridgePrivacyTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = Store(self.dir / "api.db")
        self.addCleanup(self.store.close)
        self.api = Api(self.store, mode="browser")
        self.store.set_setting("todoist_token", TOKEN)

    def test_app_info_and_get_settings_never_carry_the_token(self):
        self.assertEqual(self.api.app_info()["settings"].get("todoist_token", ""), "")
        self.assertEqual(self.api.get_settings()["settings"].get("todoist_token", ""), "")
        self.assertEqual(self.api.save_setting("theme", "dark")["settings"].get("todoist_token", ""), "")

    def test_todoist_status_reports_state_and_encryption_without_the_token(self):
        status = self.api.todoist_status()
        self.assertTrue(status["has_token"])  # 只报告“填过没有”
        self.assertIn(status["encryption"], {"aes", "dpapi", "none"})
        self.assertNotIn(TOKEN, str(status))

    def test_bridge_still_reads_the_plaintext_for_the_api_call(self):
        self.assertEqual(self.api._todoist_token(), TOKEN)


if __name__ == "__main__":
    unittest.main()
