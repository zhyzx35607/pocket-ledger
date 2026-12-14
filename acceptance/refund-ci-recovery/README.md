# 购物退款关联 CI 恢复验收

本目录保存本轮 CI 失败、修复后定向冒烟和完整工作流复跑的原始日志。所有数据均为本地合成测试数据，不包含真实账户、凭据或生产数据。

## 失败定位

- `failures/label-failure-before.log`：首次失败，交易详情把已到账退款输出为旧标签 `到账退款`，与冒烟断言要求的 `已到账退款` 不一致。
- `failures/allocation-failure-before.log`：分类分配回归失败，未拆分消费登记退款后没有持久化原消费分类分配，分类净额无法正确抵扣。
- `failures/workflow-failure-before.log`：上述问题修复过程中第二次完整工作流失败的原始日志，保留用于前后对照。

## 修复后证据

- `after/linked-refund-after.log`：定向 `python3 scripts/smoke_linked_refund.py` 通过，覆盖模板消费、两笔部分退款、全额退款、跨月分类抵扣和新进程持久化。
- `after/purchase-refund-after.log`：购物退款关联端到端冒烟通过，覆盖分类分配、超额拒绝、跨月分期、全额结清和独立 CLI 进程持久化。
- `workflow-final/workflow-01.log` 至 `workflow-33.log`：按 `.github/workflows/ci.yml` 原样执行的全部 33 个 `run` 块逐步日志。
- `workflow-final/workflow-summary.log`：完整汇总；33/33 步骤 `exit=0`，无跳过检查。
- `workflow-final/workflow-console.log`：完整工作流控制台输出副本。
- `after/app-startup.log`：应用无参数启动、首页与静态资源、交易/汇总 API、退款关联及同库重启持久化验收日志。
- `gitleaks.json`：对本次工作区执行 `gitleaks detect --no-git --source . --redact` 的空结果报告。

## 根因与修复

1. 统一 `pocket_ledger/cli.py` 交易详情中的已到账退款标签，并同步购物退款冒烟断言。
2. 在 `pocket_ledger/store.py` 中，单分类且未拆分的消费登记退款时自动持久化原分类分配；拆分消费仍要求显式分配并保留原有校验。
3. 在 `scripts/smoke_linked_refund.py` 的自动化退款命令中加入 `--yes`，避免非交互 CI 环境等待确认。
4. 新增 `tests/test_refund_links.py` 回归覆盖多笔已到账/待退款分离和未拆分退款分类分配持久化。

## 本地复核

`workflow-final/workflow-summary.log` 记录了工作流中的安装、编译、资源检查、全部端到端冒烟、单元测试和中文帮助检查；本地另行保存的原有测试、定向退款冒烟、购物退款冒烟和应用启动检查日志与最终提交一同验收。
