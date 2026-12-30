"""主题三态切换与持久化的契约测试：不依赖窗口。

重点锁定：跟随系统时根元素 data-theme 必须等于系统当前深浅色（不能删掉，
否则 :root[data-theme="dark"] 命不中），且顶栏按钮与设置页三选同步。
"""
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ThemeSourceContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "project_harness" / "web" / "app.js").read_text(encoding="utf-8")

    def test_apply_theme_keeps_concrete_data_theme_for_system_mode(self):
        self.assertIn("const effective = themeMode === 'system' ? systemTheme() : themeMode;", self.js)
        self.assertIn("document.documentElement.dataset.theme = effective;", self.js)
        self.assertNotIn("delete document.documentElement.dataset.theme", self.js)

    def test_apply_theme_syncs_settings_choice_and_binds_media_listener(self):
        self.assertIn("if (el.themeChoice) markChoice(el.themeChoice, themeMode);", self.js)
        self.assertIn("if (themeMode === 'system') applyTheme(null);", self.js)
        self.assertIn("themeMedia.addEventListener('change', onSystemThemeChange)", self.js)


class ThemePersistenceTest(unittest.TestCase):
    def test_theme_round_trips_and_clears_in_store(self):
        from project_harness.storage import Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            try:
                store.set_setting("theme", "dark")
                self.assertEqual(store.get_settings()["theme"], "dark")
                store.set_setting("theme", "light")
                self.assertEqual(store.get_settings()["theme"], "light")
                store.set_setting("theme", "")
                self.assertEqual(store.get_settings().get("theme", ""), "")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
