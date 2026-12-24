# Engineering Constitution

Owner:            <人名/角色>
Applies to:       <哪些仓库、哪些目录、哪些变更类型>
Last reviewed:    <YYYY-MM-DD>

## Principles
- 高风险实现前必须先有规格。
- 验收标准必须可观察。
- 高风险变更合并前必须有证据。
- AI 生成代码必须留在批准范围内。
- <本项目特有的一条>

## Required Gates
- Spec review:      <谁批、看什么、不放行条件>
- Design review:    <哪些变更需要、产出 ADR 还是 design.md>
- Test evidence:    <必须跑什么命令、必须新增什么测试>
- Release stop signal: <出现哪些信号必须回滚/停止放量>

## AI Coding Rules
- Allowed context:  <可加载的文档/目录；禁读的东西>
- Allowed files:    <可改路径白名单；不可改路径黑名单>
- Non-goal handling:<遇到 spec 之外的"顺手改"如何处置>
- Evidence summary: <完成后必须回报的格式>

## Exceptions
- Allowed exception: <允许豁免的场景>
- Required approver: <谁批>
- Follow-up review date: <到期复审日，逾期即失效>