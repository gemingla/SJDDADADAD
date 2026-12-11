# 目标 round 1 结论：is_tmp 合并机制排查

## 已确认事实

1. **833 五题的真实提交上下文**（LevelDB mockExam 表）：
   - entity_id = `sg9t00_pra0101tbsc2607070000046261010111308_010X`（X=题序1-5）
   - set_id = `8d8c512c5d5548f7baa8d775f48bd96a_10705`（长串格式！非 841936）
   - order = 2/3/4...（各题不同）
   - 每题独立 audio/xml hex 文件名
2. **排除项**（全部实验失败仍合并 is_tmp=1）：
   - 短串 entity 909821-909825
   - 长串 entity + 真实 set_id
   - first_column_id 1 vs 4
   - order 用 item_order / 真实 order
   - 独立 mp3 URL / 时间节奏 / set-use-time / checkstart
3. **恢复机制**：reset-score-v2 总能恢复正式 5 条记录（is_tmp=0, 80分）

## 核心假设（round 2 验证）

**签名通道差异**：
- 真实提交走原生 `EtsHelper.encode_api_body_v2`（pid 非 grlx，v2 签名）
- 我们走 grlx v1 MD5 签名
- 假设：服务端按签名 pid/版本区分会话等级 → v1 = 临时练习（is_tmp=1）
- 证据：831 单题"成功"是因单题无合并逻辑；833 多题触发合并

## round 2 计划

E听说 开启状态下，在页面内用 `hyRequest.postIt("/m/audio/sync-v2", params)`
（自动走原生 v2 签名）提交我们构造的满分参数，验证 is_tmp 是否变 0。

方法：CDP 注入 JS 直接调页面内的 hyRequest（有 token），参数用
score-pair + 长串 entity + 真实 set_id 组合。
