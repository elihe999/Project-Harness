#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""设计令牌的对比度门槛（WCAG 2.1）：文字 ≥ 4.5:1，图标与控件边界 ≥ 3:1，浅色 / 深色主题都检查。

app.css 里 :root 与 :root[data-theme="dark"] 的自定义属性就是全部颜色来源，
所以直接解析样式表逐对验证，改动令牌后能马上发现不达标的组合。
"""
import re
import unittest
from pathlib import Path

from project_harness.models import TYPE_COLORS

CSS = Path(__file__).resolve().parent.parent / "project_harness" / "web" / "app.css"
DESIGN_SYSTEM = Path(__file__).resolve().parent.parent / "design-system" / "project-harness.md"
TEXT_MINIMUM = 4.5
GRAPHIC_MINIMUM = 3.0


def parse_blocks(css: str) -> dict:
    """返回 {"light": {令牌: 值}, "dark": {…}}，各自只含该选择器块里写出来的令牌。"""
    blocks = {}
    for selector, body in re.findall(r'(:root(?:\[data-theme="dark"\])?)\s*\{([^}]*)\}', css):
        name = "dark" if "dark" in selector else "light"
        blocks[name] = {
            token[2:]: value  # 去掉 "--" 前缀，测试里直接写 bg / fg-2 这样的名字
            for token, value in re.findall(r"(--[\w-]+):\s*([^;]+);", body)
        }
    return blocks


def parse_themes(css: str) -> dict:
    """两套主题的完整取值；深色主题只覆盖一部分令牌，其余沿用浅色的值。"""
    light, dark = parse_blocks(css)["light"], parse_blocks(css)["dark"]
    return {"light": light, "dark": {**light, **dark}}


def parse_color(value: str):
    """把 #rgb / #rrggbb / rgba() 解析成 (r, g, b, alpha)。"""
    value = value.strip()
    match = re.fullmatch(r"#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", value)
    if match:
        digits = match.group(1)
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits)
        channels = [int(digits[index:index + 2], 16) for index in (0, 2, 4)]
        alpha = int(digits[6:8], 16) / 255 if len(digits) == 8 else 1.0
        return (*channels, alpha)
    match = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)", value)
    if match:
        alpha = match.group(4)
        return (float(match.group(1)), float(match.group(2)), float(match.group(3)),
                float(alpha) if alpha else 1.0)
    raise ValueError(f"不是颜色值：{value}")


def over(top, bottom):
    """把带透明度的 top 叠在 bottom 上（alpha compositing）。"""
    r, g, b, alpha = top
    return (
        r * alpha + bottom[0] * (1 - alpha),
        g * alpha + bottom[1] * (1 - alpha),
        b * alpha + bottom[2] * (1 - alpha),
        1.0,
    )


def luminance(color) -> float:
    def linear(channel):
        channel /= 255
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = color[:3]
    return 0.2126 * linear(red) + 0.7152 * linear(green) + 0.0722 * linear(blue)


def contrast(first, second) -> float:
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


# 下面每个条目是 (说明, 前景, 背景)，前景 / 背景都是“从一套令牌算出颜色”的函数
solid = lambda name: lambda tokens: parse_color(tokens[name])  # noqa: E731
fixed = lambda value: lambda tokens: parse_color(value)  # noqa: E731
tint = lambda name, share, base: (  # noqa: E731  color-mix(in srgb, var(--name) share%, transparent) 叠在 base 上
    lambda tokens: over(parse_color(tokens[name])[:3] + (share,), parse_color(tokens[base])))
soft = lambda name, base: (  # noqa: E731  rgba() 形式的柔和底色叠在 base 上
    lambda tokens: over(parse_color(tokens[name]), parse_color(tokens[base])))

DANGER_TEXT = solid("danger-text")

# 每个条目是 (说明, 前景, 背景)
TEXT_PAIRS = [
    ("正文 / 页面底色", solid("fg"), solid("bg")),
    ("正文 / 面板", solid("fg"), solid("surface")),
    ("正文 / 选中的行、选中的分段按钮", solid("fg"), solid("surface-active")),
    ("次要文字 / 页面底色", solid("fg-2"), solid("bg")),
    ("次要文字 / 面板", solid("fg-2"), solid("surface")),
    ("次要文字 / 选中的行", solid("fg-2"), solid("surface-active")),
    ("次要文字 / 悬停的行", solid("fg-2"), solid("surface-hover")),
    ("提示条文字", solid("on-inverse"), solid("surface-inverse")),
    ("主按钮文字", fixed("#ffffff"), solid("accent-fill")),
    ("危险按钮文字", solid("on-danger"), solid("danger-fill")),
    ("错误文字 / 面板", DANGER_TEXT, solid("surface")),
    ("错误文字 / 错误摘要的浅色底", DANGER_TEXT, soft("danger-soft", "surface")),
    ("删除按钮悬停时的文字", DANGER_TEXT, soft("danger-soft", "bg")),
    ("暂停状态的标签文字", solid("busy-text"), tint("busy", 0.2, "bg")),
]

GRAPHIC_PAIRS = [
    ("占位图标、搜索图标", solid("fg-3"), solid("bg")),
    ("占位图标 / 面板", solid("fg-3"), solid("surface")),
    ("选中项目的图标", solid("accent"), solid("surface-active")),
    ("菜单里的对勾", solid("accent"), solid("surface")),
    ("待开始的图标", solid("idle"), solid("bg")),
    ("进行中的图标、分布条", solid("busy"), solid("bg")),
    ("进行中的图标 / 面板", solid("busy"), solid("surface")),
    ("已完成的图标、分布条", solid("ok"), solid("bg")),
    ("已取消 / 高优先级的图标", solid("urgent"), solid("bg")),
    ("焦点环 / 页面底色", solid("focus"), solid("bg")),
    ("焦点环 / 面板", solid("focus"), solid("surface")),
    ("提示条上的错误图标", solid("danger-inverse"), solid("surface-inverse")),
    ("输入框、分段按钮的边框", solid("border-strong"), solid("surface")),
    ("输入框边框 / 页面底色", solid("border-strong"), solid("bg")),
]


class ContrastTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.themes = parse_themes(CSS.read_text(encoding="utf-8"))

    def check(self, theme, pairs, minimum):
        tokens = self.themes[theme]
        problems = [
            f"{label}：{contrast(foreground(tokens), background(tokens)):.2f}:1（要求 {minimum}:1）"
            for label, foreground, background in pairs
            if contrast(foreground(tokens), background(tokens)) < minimum
        ]
        self.assertEqual(problems, [], f"{theme} 主题不达标：\n" + "\n".join(problems))

    def test_both_themes_define_the_core_tokens(self):
        for theme in ("light", "dark"):
            for token in ("bg", "surface", "fg", "fg-2", "accent", "danger", "busy"):
                self.assertIn(token, self.themes[theme], f"{theme} 缺少 --{token}")

    def test_light_theme_text_contrast(self):
        self.check("light", TEXT_PAIRS, TEXT_MINIMUM)

    def test_dark_theme_text_contrast(self):
        self.check("dark", TEXT_PAIRS, TEXT_MINIMUM)

    def test_light_theme_graphic_contrast(self):
        self.check("light", GRAPHIC_PAIRS, GRAPHIC_MINIMUM)

    def test_dark_theme_graphic_contrast(self):
        self.check("dark", GRAPHIC_PAIRS, GRAPHIC_MINIMUM)


def parse_design_system(markdown: str) -> dict:
    """读取设计系统文件的四张令牌表，返回 {(小节名, 令牌): 值}。"""
    rows, section = {}, None
    for line in markdown.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        match = re.match(r"\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|", line)
        if match and section:
            rows[(section, match.group(1))] = match.group(2)
    return rows


def is_color(value: str) -> bool:
    value = value.strip()
    return value.startswith("#") or value.startswith(("rgb(", "rgba("))


def squish(value: str) -> str:
    return re.sub(r"\s+", "", value).lower()


def documented_key(name: str):
    """设计系统文件里的令牌名 → (主题, 令牌)：`--bg` 属于浅色，`dark --bg` 是深色主题的覆盖。"""
    if name.startswith("dark --"):
        return "dark", name[len("dark --"):]
    return "light", name[2:]


class DesignSystemFileTestCase(unittest.TestCase):
    """design-system/project-harness.md 必须和 app.css 的令牌保持一致：改了一边就要改另一边。"""

    @classmethod
    def setUpClass(cls):
        cls.blocks = parse_blocks(CSS.read_text(encoding="utf-8"))
        cls.rows = parse_design_system(DESIGN_SYSTEM.read_text(encoding="utf-8"))

    def colors_by_theme(self):
        """{(主题, 令牌): 值}；文件里浅色的条目对两套主题都成立，深色的条目只属于深色。"""
        colors = {}
        for (section, name), value in self.rows.items():
            if section != "Colors":
                continue
            theme, token = documented_key(name)
            if theme == "light":
                colors.setdefault(("dark", token), value)
            colors[(theme, token)] = value
        return colors

    def test_every_color_token_is_documented_with_the_same_value(self):
        documented = self.colors_by_theme()
        for theme in ("light", "dark"):
            for token, value in self.blocks[theme].items():
                if not is_color(value):
                    continue
                with self.subTest(theme=theme, token=token):
                    self.assertIn((theme, token), documented, "设计系统文件里缺少这个颜色令牌")
                    self.assertEqual(squish(documented[(theme, token)]), squish(value))

    def test_documented_colors_all_exist_in_the_stylesheet(self):
        defined = {(theme, token) for theme in ("light", "dark")
                   for token, value in self.blocks[theme].items() if is_color(value)}
        for (section, name) in self.rows:
            if section == "Colors":
                with self.subTest(token=name):
                    self.assertIn(documented_key(name), defined, "设计系统文件里有，样式表里没有")

    def test_spacing_tokens_are_documented_with_the_same_value(self):
        documented = {name[2:]: squish(value) for (section, name), value in self.rows.items()
                      if section == "Spacing"}
        scale = {token: squish(value) for token, value in self.blocks["light"].items()
                 if token.startswith("space-")}
        self.assertEqual(documented, scale)

    def test_spacing_token_names_are_their_pixel_values(self):
        for token, value in self.blocks["light"].items():
            if token.startswith("space-"):
                with self.subTest(token=token):
                    self.assertEqual(value.strip(), f"{token[len('space-'):]}px")


class TypePaletteContrastTestCase(unittest.TestCase):
    """工单类型的预设调色板：每个颜色在浅色 / 深色背景下都满足图形 3:1。

    类型色作为小圆点 / 色块属于图形元素（不承载文字），所以按 3:1 门槛校验；色板被
    models.TYPE_COLORS 与前端共用，这里保证「好看且可读」不是随口说说。
    """

    @classmethod
    def setUpClass(cls):
        cls.themes = parse_themes(CSS.read_text(encoding="utf-8"))

    def test_palette_colors_are_valid_and_unique(self):
        for color in TYPE_COLORS:
            with self.subTest(color=color):
                self.assertRegex(color, r"^#[0-9a-f]{6}$")
        self.assertEqual(len(set(TYPE_COLORS)), len(TYPE_COLORS), "调色板里有重复颜色")

    def test_every_type_color_is_visible_on_both_themes(self):
        problems = []
        for theme in ("light", "dark"):
            tokens = self.themes[theme]
            for base in ("bg", "surface"):
                background = parse_color(tokens[base])
                for color in TYPE_COLORS:
                    ratio = contrast(parse_color(color), background)
                    if ratio < GRAPHIC_MINIMUM:
                        problems.append(f"{theme} --{base} 上 {color}：{ratio:.2f}:1（要求 {GRAPHIC_MINIMUM}:1）")
        self.assertEqual(problems, [], "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
