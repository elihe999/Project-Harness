---
name: project-harness
sources:
  - project_harness/web/app.css
---

# project-harness

project-harness 界面的设计系统，机器可读版：`design-lint.mjs` 读取下面四张令牌表。
权威来源是 `project_harness/web/app.css` 里 `:root` 与 `:root[data-theme="dark"]` 的自定义属性；
改颜色 / 字体 / 间距时两处一起改（`dark --名字` 是深色主题覆盖的取值，没有列出的沿用浅色）。

风格取向：参照 Linear——近乎无彩色的中性色，加唯一的靛紫强调色；层级靠亮度和细边框表达，不靠阴影和彩色块。

## Colors

| Token | Value | Use |
| --- | --- | --- |
| `--bg` | `#f7f8f8` | 页面底色：侧栏、需求列表 |
| `--surface` | `#ffffff` | 面板：详情面板、对话框、菜单、输入框 |
| `--surface-hover` | `#eff1f3` | 行、按钮的悬停态 |
| `--surface-active` | `#e6e8ec` | 选中的行 / 项目；分段控件的轨道 |
| `--surface-inverse` | `#282a30` | 反色按钮、提示条 |
| `--surface-inverse-hover` | `#3a3d45` | 反色按钮的悬停态 |
| `--on-inverse` | `#f7f8f8` | 反色底上的文字 |
| `--fg` | `#282a30` | 正文、标题 |
| `--fg-2` | `#5f6368` | 次要文字：编号、时间、表头、提示 |
| `--fg-3` | `#8a8f98` | 占位图标、低 / 中优先级图标（只用于图形，不用于文字） |
| `--border` | `#e3e5e9` | 分隔线（不承载交互，不要求对比度） |
| `--border-strong` | `#868c96` | 控件边界：输入框、按钮、复选框；对相邻底色 ≥ 3:1 |
| `--accent` | `#5e6ad2` | 强调色（图形）：选中项目的图标、菜单对勾 |
| `--accent-fill` | `#5e6ad2` | 主按钮底色 |
| `--accent-hover` | `#4d59c2` | 主按钮的悬停态 |
| `--accent-soft` | `rgba(94, 106, 210, 0.12)` | 新建 / 刚改状态的那一行的短暂高亮 |
| `--danger` | `#c9372c` | 错误图形（输入框的红边） |
| `--danger-fill` | `#c9372c` | 危险按钮底色 |
| `--danger-hover` | `#b32e24` | 危险按钮的悬停态 |
| `--on-danger` | `#ffffff` | 危险按钮上的文字 |
| `--danger-soft` | `rgba(201, 55, 44, 0.1)` | 错误摘要、确认图标的浅红底 |
| `--danger-text` | `#b32e24` | 错误文字、删除按钮的文字（压在浅红底上也 ≥ 4.5:1） |
| `--danger-inverse` | `#ff8a80` | 提示条（反色底）上的错误图标 |
| `--ok` | `#1a7f4c` | 已完成 |
| `--busy` | `#b88200` | 进行中（偏深的琥珀色，浅色底上 ≥ 3:1） |
| `--busy-text` | `#7a5800` | “已暂停”标签的文字（压在 20% 琥珀色底上） |
| `--idle` | `#8a8f98` | 待开始、已取消 |
| `--urgent` | `#b53c0a` | 高优先级图标 |
| `--focus` | `#5f6368` | 焦点环 |
| `--backdrop` | `rgba(40, 42, 48, 0.45)` | 对话框后面的遮罩 |
| `--terminal-bg` | `#1e1e1e` | 终端与终端预览的默认底色（独立于界面主题，可在设置页改成任意配色） |
| `--terminal-fg` | `#e6e6e6` | 终端与终端预览的默认前景色 |
| `dark --bg` | `#0f1011` | 深色主题 |
| `dark --surface` | `#161719` | 深色主题 |
| `dark --surface-hover` | `#1d1e21` | 深色主题 |
| `dark --surface-active` | `#26272c` | 深色主题 |
| `dark --surface-inverse` | `#f2f3f5` | 深色主题 |
| `dark --surface-inverse-hover` | `#ffffff` | 深色主题 |
| `dark --on-inverse` | `#16181c` | 深色主题 |
| `dark --fg` | `#f2f3f5` | 深色主题 |
| `dark --fg-2` | `#a0a5ae` | 深色主题 |
| `dark --fg-3` | `#7b808a` | 深色主题 |
| `dark --border` | `rgba(255, 255, 255, 0.08)` | 深色主题 |
| `dark --border-strong` | `rgba(255, 255, 255, 0.38)` | 深色主题 |
| `dark --accent` | `#9497f7` | 深色主题 |
| `dark --accent-hover` | `#6f7ae0` | 深色主题 |
| `dark --accent-soft` | `rgba(148, 151, 247, 0.2)` | 深色主题 |
| `dark --danger` | `#ff8a80` | 深色主题 |
| `dark --danger-fill` | `#d13d30` | 深色主题 |
| `dark --danger-hover` | `#c9372c` | 深色主题 |
| `dark --danger-soft` | `rgba(255, 138, 128, 0.14)` | 深色主题 |
| `dark --danger-text` | `#ff8a80` | 深色主题 |
| `dark --danger-inverse` | `#c9372c` | 深色主题 |
| `dark --ok` | `#62cf98` | 深色主题 |
| `dark --busy` | `#e8c04a` | 深色主题 |
| `dark --busy-text` | `#e6c766` | 深色主题 |
| `dark --idle` | `#9298a1` | 深色主题 |
| `dark --urgent` | `#ffa276` | 深色主题 |
| `dark --focus` | `#c9ced6` | 深色主题 |
| `dark --backdrop` | `rgba(0, 0, 0, 0.6)` | 深色主题 |

## Fonts

| Token | Value | Use |
| --- | --- | --- |
| `--font-sans` | `"Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "PingFang SC", system-ui, sans-serif` | 界面正文（14px / 行高 22px） |
| `--font-display` | `"Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "PingFang SC", sans-serif` | 标题（20px，字距 -0.02em）；中文与正文同一套字形 |
| `--font-mono` | `"JetBrains Mono", "Cascadia Mono", "Microsoft YaHei UI", ui-monospace, Consolas, monospace` | 需求编号 REQ-001、代码路径、终端；拉丁字形来自打包的 `web/fonts/*.woff2`（SIL OFL 1.1），汉字回落到雅黑 |

## Spacing

2px 网格：令牌名就是像素值，margin / padding / gap 一律取自这里。

| Token | Value | Use |
| --- | --- | --- |
| `--space-2` | `2px` | 图标与文字的间隙、分段控件的内边距 |
| `--space-4` | `4px` | 菜单内边距、快捷键提示的水平内边距 |
| `--space-6` | `6px` | 图标与文字、状态与数字的间隙 |
| `--space-8` | `8px` | 控件之间的间隙；按钮、标签的水平内边距 |
| `--space-10` | `10px` | 按钮、输入框的水平内边距 |
| `--space-12` | `12px` | 侧栏内边距、单元格左右内边距 |
| `--space-16` | `16px` | 工具栏内边距 |
| `--space-20` | `20px` | 面板内边距 |
| `--space-24` | `24px` | 项目头部的左右内边距 |
| `--space-32` | `32px` | 空状态的内边距 |

## Radii

| Token | Value | Use |
| --- | --- | --- |
| `--radius-sm` | `4px` | 分段按钮、快捷键提示 |
| `--radius-md` | `6px` | 按钮、输入框、侧栏项目、提示条 |
| `--radius-lg` | `8px` | 菜单 |
| `--radius-xl` | `12px` | 对话框 |
| `--radius-pill` | `999px` | 状态标签、分布条 |

## Usage

- 颜色只使用 `## Colors` 里的令牌（`var(--name)`），不写新的色值；透明度变体（同一颜色的 rgba）可以接受。
  白色 `#fff` 只出现在实心按钮（主按钮、危险按钮）上的文字和图标描边上。
- 强调色 `--accent` 每一屏最多两处可见：主操作按钮（新增需求 / 新建第一个项目）和侧栏里选中项目的图标。
  其它交互一律用中性色（`--surface-*`、`--fg-*`）表达。
- 语义色各有唯一用途：`--ok` 已完成、`--busy` 进行中 / 已暂停、`--urgent` 高优先级、`--danger*` 破坏性操作与错误。
  不要把它们当作装饰色。
- 对比度门槛由 `tests/test_design_tokens.py` 强制：文字 ≥ 4.5:1，图标与控件边界 ≥ 3:1，浅色、深色两套都要过。
- 字重只用三档：400（正文）、500（按钮、选中的行、标签）、600（标题）。字号只用 12 / 14 / 20px。
- 不用纯黑 `#000` 和纯白 `#ffffff` 作大面积底色；阴影只用于对话框、菜单、提示条这些浮层。
- 图标一律用 `index.html` 里的 SVG symbol（1.6px 描边的单线图标），不用 emoji。
- 动效：即时反馈 80ms、确认 150ms、进场 220ms、骨架脉冲 1200ms，缓动 `cubic-bezier(0.2, 0, 0, 1)`；
  `prefers-reduced-motion` 下只保留淡入淡出。
