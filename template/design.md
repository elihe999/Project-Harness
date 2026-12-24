# Design: {功能名称}

## Context
- Stack/repo area: {写明仓库区域、模块或技术栈}
- Users/reviewers: {写明受影响角色或评审者}

## Goals
- 让实现与 `proposal.md` 和 `spec.md` 中的验收标准保持一致。
- 把边界、失败路径、兼容性和证据要求提前进入评审。
- 支持小步实现，而不是一次性重构相邻模块。

## 需要满足的验收标准
- {至少补两条可观察、可测试的验收标准}

## Non-goals
- {列出本次明确不做的事}

## Decisions
1. 先实现满足 AC-1 的最小路径，再补失败路径和边界路径。
2. 所有新增行为必须能映射到 `spec.md` 的一条验收标准。
3. 每个高风险路径都要在 `test-evidence.md` 中留下证明。

## Constraints
- {列出兼容性、灰度、数据或契约约束}

## Risks and trade-offs
- {列出失败路径或迁移风险}

## Rollout and rollback
- Rollout: 尽可能放在功能开关或分阶段发布之后。
- Watch: {列出上线观察指标或回滚信号}
- Rollback: {写明回滚动作：关开关、revert 或迁移回退}