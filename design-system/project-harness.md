---
name: project-harness
sources:
  - project_harness/web/app.css
---

# project-harness

project-harness 界面的设计系统，机器可读版：`design-lint.mjs` 读取下面四张令牌表。
权威来源是 `project_harness/web/app.css` 里 `:root` 与 `:root[data-theme="dark"]` 的自定义属性；
改颜色 / 字体 / 间距时两处一起改（`dark --名字` 是深色主题覆盖的取值，没有列出的沿用浅色）。

风格取向：WattVision 式数据面板——青色强调、告警红、正常绿；卡片 16px 圆角、1px 边框、8px 间距节奏。
深色主题是主形态（`#121212` 底、`#1E1E1E` 卡片、`#00E5FF` 强调、`#FF453A` 告警、`#32D74B` 正常）；
浅色主题沿用同一套青色 / 红 / 绿语义，只把底色换成偏冷浅灰 `#F0F2F5`、面板换成非纯白 `#F8F9FB`。

## Colors

| Token | Value | Use |
| --- | --- | --- |
| `--bg` | `#f0f2f5` | 浅色主题：页面底色（偏冷浅灰） |
| `--surface` | `#f8f9fb` | 浅色主题：卡片、面板（非纯白） |
| `--surface-hover` | `#e8ebf0` | 浅色主题：行、按钮的悬停态 |
| `--surface-active` | `#dde1e8` | 浅色主题：选中的行 / 项目 |
| `--surface-inverse` | `#121212` | 浅色主题：反色按钮、提示条 |
| `--surface-inverse-hover` | `#2c2c2e` | 浅色主题：反色按钮的悬停态 |
| `--on-inverse` | `#f5f5f7` | 浅色主题：反色底上的文字 |
| `--fg` | `#121212` | 浅色主题：正文、标题 |
| `--fg-2` | `#545a63` | 浅色主题：次要文字 |
| `--fg-3` | `#7a7f88` | 浅色主题：占位图标（只用于图形） |
| `--border` | `#d5d9e0` | 浅色主题：分隔线、卡片边框 |
| `--border-strong` | `#767c86` | 浅色主题：控件边界 |
| `--accent` | `#00879e` | 浅色主题：青色强调（图形、选中、焦点） |
| `--accent-fill` | `#00b8d4` | 浅色主题：主按钮底色 |
| `--accent-hover` | `#00a5be` | 浅色主题：主按钮的悬停态 |
| `--accent-soft` | `rgba(0, 135, 158, 0.12)` | 浅色主题：强调浅底 |
| `--on-accent` | `#121212` | 浅色主题：青色底上的深色文字 |
| `--danger` | `#d70015` | 浅色主题：告警红 |
| `--danger-fill` | `#d70015` | 浅色主题：危险按钮底色 |
| `--danger-hover` | `#b30012` | 浅色主题：危险按钮的悬停态 |
| `--on-danger` | `#ffffff` | 浅色主题：危险按钮上的文字 |
| `--danger-soft` | `#ffe5e3` | 浅色主题：告警框底色 |
| `--danger-text` | `#b30012` | 浅色主题：告警文字 |
| `--danger-inverse` | `#ff8a80` | 浅色主题：提示条上的错误图标 |
| `--ok` | `#157f3b` | 浅色主题：正常 / 已完成 |
| `--busy` | `#a67500` | 浅色主题：进行中 / 暂停 |
| `--busy-text` | `#6b4d00` | 浅色主题：暂停标签文字 |
| `--idle` | `#6e737d` | 浅色主题：待开始、已取消 |
| `--urgent` | `#b53c0a` | 浅色主题：高优先级 |
| `--focus` | `#00879e` | 浅色主题：焦点环 |
| `--backdrop` | `rgba(18, 18, 18, 0.45)` | 浅色主题：对话框遮罩 |
| `--terminal-bg` | `#1e1e1e` | 终端与终端预览的默认底色（独立于界面主题，可在设置页改成任意配色） |
| `--terminal-fg` | `#e6e6e6` | 终端与终端预览的默认前景色 |
| `dark --bg` | `#121212` | 深色主题：主背景 |
| `dark --surface` | `#1e1e1e` | 深色主题：卡片、面板 |
| `dark --surface-hover` | `#252525` | 深色主题：表格行悬停 |
| `dark --surface-active` | `#2c2c2e` | 深色主题：选中态 |
| `dark --surface-inverse` | `#f2f2f7` | 深色主题：反色按钮、提示条 |
| `dark --surface-inverse-hover` | `#ffffff` | 深色主题：反色按钮悬停 |
| `dark --on-inverse` | `#121212` | 深色主题：反色底上的文字 |
| `dark --fg` | `#ffffff` | 深色主题：主文字 |
| `dark --fg-2` | `#98989d` | 深色主题：次要文字 |
| `dark --fg-3` | `#6e6e73` | 深色主题：占位图标（只用于图形） |
| `dark --border` | `#2c2c2e` | 深色主题：卡片边框、表格分隔线 |
| `dark --border-strong` | `#7c7c82` | 深色主题：控件边界 |
| `dark --accent` | `#00e5ff` | 深色主题：青色强调（数据、选中、焦点） |
| `dark --accent-fill` | `#00e5ff` | 深色主题：主按钮底色 |
| `dark --accent-hover` | `#33ebff` | 深色主题：主按钮悬停 |
| `dark --accent-soft` | `rgba(0, 229, 255, 0.14)` | 深色主题：强调浅底 |
| `dark --on-accent` | `#121212` | 深色主题：青色底上的深色文字 |
| `dark --danger` | `#ff453a` | 深色主题：告警红 |
| `dark --danger-fill` | `#ff453a` | 深色主题：危险按钮底色 |
| `dark --danger-hover` | `#ff6259` | 深色主题：危险按钮悬停 |
| `dark --on-danger` | `#121212` | 深色主题：危险按钮上的深色文字 |
| `dark --danger-soft` | `#3a1c1c` | 深色主题：告警框底色 |
| `dark --danger-text` | `#ff453a` | 深色主题：告警文字 |
| `dark --danger-inverse` | `#c9372c` | 深色主题：提示条上的错误图标 |
| `dark --ok` | `#32d74b` | 深色主题：正常 / 已完成 |
| `dark --busy` | `#ffd60a` | 深色主题：进行中 / 暂停 |
| `dark --busy-text` | `#ffd60a` | 深色主题：暂停标签文字 |
| `dark --idle` | `#98989d` | 深色主题：待开始、已取消 |
| `dark --urgent` | `#ff9f0a` | 深色主题：高优先级 |
| `dark --focus` | `#00e5ff` | 深色主题：焦点环 |
| `dark --backdrop` | `rgba(0, 0, 0, 0.7)` | 深色主题：对话框遮罩 |

## Fonts

| Token | Value | Use |
| --- | --- | --- |
| `--font-sans` | `"Inter", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "PingFang SC", system-ui, sans-serif` | 界面正文（14px / 行高 22px） |
| `--font-display` | `"Inter", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "PingFang SC", sans-serif` | 标题（24px SemiBold，字距 -0.02em）；中文与正文同一套字形 |
| `--font-mono` | `"JetBrains Mono", "Cascadia Mono", "Microsoft YaHei UI", ui-monospace, Consolas, monospace` | 需求编号 REQ-001、KPI / 百分比数字、代码路径、终端；拉丁字形来自打包的 `web/fonts/*.woff2`（SIL OFL 1.1），汉字回落到雅黑 |

## Spacing

2px 网格：令牌名就是像素值，margin / padding / gap 一律取自这里；卡片内边距 20px，主要节奏用 8 / 16 / 24 / 32px。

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
| `--radius-xl` | `16px` | 卡片、对话框 |
| `--radius-pill` | `999px` | 状态标签、分布条 |

## Usage

- 颜色只使用 `## Colors` 里的令牌（`var(--name)`），不写新的色值；透明度变体（同一颜色的 rgba）可以接受。
  实心按钮上的文字用 `--on-accent` / `--on-danger`，不要写死 `#fff`。
- 强调色 `--accent`（深色主题为青色 `#00E5FF`）用于主操作按钮、关键数据、选中项目与焦点环；
  其它交互用中性色（`--surface-*`、`--fg-*`）表达。
- 语义色各有唯一用途：`--ok` 正常 / 已完成、`--busy` 进行中 / 已暂停、`--urgent` 高优先级、
  `--danger*` 告警 / 错误 / 破坏性操作。告警框用 `--danger-soft` 底色 + 左侧 4px `--danger` 边。
- 卡片（总览卡片、对话框）用 `--surface` 底、1px `--border` 边框、`--radius-xl`（16px）圆角、`--space-20` 内边距；
  表格行用 1px `--border` 底边，悬停 `--surface-hover`。
- 对比度门槛由 `tests/test_design_tokens.py` 强制：文字 ≥ 4.5:1，图标与控件边界 ≥ 3:1，浅色、深色两套都要过。
- 字重只用三档：400（正文）、500（按钮、选中的行、标签）、600（标题）。字号只用 12 / 14 / 24px；
  KPI / 百分比数字用 `--font-mono`。
- 两套主题都不用纯白作大面积底色（浅色用 `#F0F2F5` / `#F8F9FB`，深色用 `#121212` / `#1E1E1E`）；
  阴影只用于对话框、菜单、提示条这些浮层。
- 图标一律用 `index.html` 里的 SVG symbol（1.6px 描边的单线图标），不用 emoji。
- 动效：即时反馈 80ms、确认 150ms、进场 220ms、骨架脉冲 1200ms，缓动 `cubic-bezier(0.2, 0, 0, 1)`；
  `prefers-reduced-motion` 下只保留淡入淡出。
