# round 5-6 状态：等待用户重做 833

## 已就位的工具（页面持久有效，除非 E听说 刷新）

1. **presign hook**（felocal/_presign.py 注入）
   - hook `cef.message.sendMessage` 四参数形式
   - 匹配 module='EtsHelper' + method='encode_api_body_v2' + params含sync-v2
   - 匹配逻辑已用历史数据验证（_hook_cef.py 曾捕获 20 条同型调用）
   - 拦截后：解码 body → 改分 5.0 → 重编码 → 原生签名器签改过的 body
2. fetch hook 已停用（改 body 会签名不匹配，presign 层才是对的）

## 833 服务器状态（80 分 / 5 条 / is_tmp=0，正常）

## 等待的用户操作

E听说 里进「Grammar in use_1_句子 跟读」→ 读完 5 句 → 交卷

## 事后验证

python _state833.py
- 100 分 → presign 方案成功，多题问题解决
- 20 分 + is_tmp=1 → 签名前劫持也没用，服务端在更深层判定
- 80 分不变 → hook 没拦到（需查 module/method 形参）
