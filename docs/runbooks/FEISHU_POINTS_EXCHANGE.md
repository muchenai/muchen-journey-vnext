# Journey 经验兑换公司积分

学员在个人主页兑换时，Journey 通过配置的飞书机器人把申请写入「journey积分管理」。每笔使用唯一兑换单号。沿用 Journey 的比例，每 10 经验兑换 1 积分。正式积分余额与发放凭证由公司的积分系统维护。

## 飞书负责人

1. 在写表机器人 Muchen Journey 的「权限管理」中确认应用身份拥有多维表格的**查询记录**（`base:record:retrieve`）和**新增记录**（`base:record:create`）权限。新增的权限随应用版本发布生效。
2. 请表格所有者在多维表格的文档权限中加入该应用，允许它在「journey积分管理」读取和新增兑换记录。使用公司「积分汇总」入账时，应用还需要读取这两张表的字段配置和汇总记录，并更新原兑换记录的记账字段。按表和字段设置高级权限，限制记账字段的编辑范围。飞书返回 `1254302` 时，核查应用角色和记录访问范围。[飞书多维表格权限说明](https://open.feishu.cn/document/docs/bitable-v1/faq?lang=zh-CN)
3. 交给运维该多维表格的 `app_token` 和目标数据表的 `table_id`。地址为 `/base/…` 时，多维表格标识在路径中。地址为 `/wiki/…` 时，由有权限的身份调用「获取知识空间节点信息」，取类型为 `bitable` 的 `obj_token`。服务端保存此标识后，日常兑换直接访问数据表。[飞书官方获取方法](https://aily.feishu.cn/hc/1u7kleqg_p28dke0s)
4. 登录和写表使用不同应用时，确认它们属于同一企业且可通过统一用户标识关联，各自具备读取目标员工基本信息的权限和通讯录可见范围。Journey 用登录应用查出员工的 `union_id`，再用写表机器人查出该员工在机器人下的 `open_id`。核对失败时，学员保留全部可用经验。[飞书用户标识说明](https://open.feishu.cn/document/platform-overveiw/basic-concepts/user-identity-introduction/introduction)

| 字段 | 类型 | 约定 |
| --- | --- | --- |
| 兑换单号 | 文本，主字段 | Journey 生成的 UUID。公司积分系统按它防止重复发放 |
| 兑换员工 | 人员，单选 | 当前学员经验证的公司飞书身份 |
| 消耗经验 | 数字，整数 | 本次预留的 Journey 经验 |
| 兑换积分 | 数字，整数 | 本次请求发放的公司积分 |
| 兑换时间 | 日期，含时间 | Journey 接单时间 |
| 到账状态 | 单选 | 待入账、已入账、入账失败 |
| 到账时间 | 日期，含时间 | 公司积分系统实际记账的时间 |
| 入账凭证 | 文本 | 公司积分系统的流水号 |

## 公司积分系统

### 使用飞书「积分汇总」正式入账

`FEISHU_MALL_SUMMARY_TABLE_ID` 指向同一多维表格内的「积分汇总」。商城的「累计获得的积分」和「可用积分」在原公式上各加一次「Journey 兑换积分」。每位员工的「Journey 账户行号」取其汇总记录的 `RECORD_ID()`，用于归集明细。

| 表 | 字段 | 配置 |
| --- | --- | --- |
| journey积分管理 | Journey 入账账户 | 文本，保存员工的汇总记录 ID |
| journey积分管理 | Journey 已记账积分 | 数值，保存原单实际记入的整数积分 |
| 积分汇总 | Journey 账户行号 | 公式 `RECORD_ID()` |
| 积分汇总 | Journey 兑换积分 | 按本行账户行号筛选兑换明细中的入账账户，对已记账积分求和，空结果为零 |

Journey 用兑换单中的飞书人员标识找到唯一的汇总记录，核对原兑换单后，在原行保存「Journey 入账账户」「Journey 已记账积分」和实际入账时间。Journey 读回这笔原单并核对该账户的 Journey 积分后，才写入「已入账」和入账凭证。凭证包含正式兑换明细的表 ID 和原记录 ID，可用于定位入账行。重试沿用原行。启用前已经提交的正式待入账单也会由同一轮询任务处理。

新兑换单保存成功后会唤醒后台。飞书能立即返回最新数据时，后台会连续完成记账、核对汇总和读取回执。学员可以在个人主页看到状态更新。如果飞书限流、公式还在计算或回执暂时无法核实，订单继续显示「待入账」，后台稍后重试同一笔兑换。学员无需再次提交。

### 使用其他公司账本

消费「待入账」记录，按兑换单号在公司积分账本中幂等记账。若同一单号已经入账，返回原流水号。入账成功后，一次回写「已入账」、到账时间和入账凭证。只有确认本单没有发放积分且不会继续执行时才回写「入账失败」，并将到账时间、入账凭证留空。处理尚未结束或结果不确定时保留「待入账」。后台故障恢复后，补查仍在待入账的记录。

Journey 会定期读取原记录。待入账期间预留经验，确认到账后计入已兑换，确认失败后释放预留。公司侧若使用飞书自动化或人工审核，也需遵守同一套回写规则。

## Journey 运维

1. 在 GitHub 的 `production-canary-uat` 环境设置写表机器人的 `FEISHU_MALL_APP_ID`、`FEISHU_MALL_APP_SECRET` 和目标表的 `FEISHU_MALL_BASE_TOKEN`、`FEISHU_MALL_TABLE_ID`。登录应用沿用公司现有的 OAuth 凭据和通讯录配置。
2. 将发布改动合入 `main`，等该提交的 `Mainline Candidate Gate` 成功。从 `main` 运行 `Feishu Points Exchange Release`，在 `expected_commit` 填完整提交 SHA，在 `package_run` 填上述成功构建的运行编号。确认公司积分系统已接通自动记账和回写后，勾选 `exchange_enabled`。
3. 发布流程检查写表配置和员工身份关联，升级数据库至 `0073_mall_exchange_delivery`，并部署配套 API 和学员端。开启兑换时，流程为运行账号授予下列权限。API 的兑换线程通过数据库行锁领取订单，生产环境使用 `APP_ENV=production`。

```sql
BEGIN;
GRANT SELECT, INSERT ON TABLE public.mall_point_exchanges TO journey_next_runtime;
GRANT SELECT, INSERT ON TABLE public.mall_exchange_deliveries TO journey_next_runtime;
GRANT UPDATE (create_started_at, record_id, status, receipt, credited_at, next_attempt_at, attempts)
    ON TABLE public.mall_exchange_deliveries TO journey_next_runtime;
COMMIT;
```

## 对账

如有一笔兑换长时间待入账，按同一「兑换单号」核对飞书可见范围、兑换员工、经验、积分以及公司流水。确保应用可以查询自己新建的记录。修复权限或补齐公司回写后，Journey 会在后续轮询时重新核对。

如果请求可能已经送达而飞书查询不到行，系统保留经验预留。积分负责人应先在**飞书表及公司积分账本**两侧核实这笔单号，再恢复原行或依据原单据补录同号记录。数据表、飞书应用或组织标识变更时，原待入账单仍绑定原目标，请先处理完这些订单再切换。

关闭 `FEISHU_MALL_EXCHANGE_ENABLED` 会暂停新申请和待处理订单的同步。保留 0073 及对应钱包代码，恢复配置后继续对账。已有交付记录时，迁移会阻止删除这些记录的数据库降级。
