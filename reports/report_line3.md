# 线③：本地重评 / 上传 API 链路梳理

结论先行：**重评的 HTTP + OSS 链路可以在 E听说页面运行时复刻，但离线复刻签名不可成立；原文 mp3 走完整链路后拿到的是 `is_rejected=true / total_score=0 / reject_type=128` 的拒绝结果，拿不到有效分。**

分类口径：
- **已验证**：来自 `data/js/index.js`、`data/js/etshelper.js`、`data/cef_calls.json` 的直接证据。
- **推断**：由调用顺序和 bundle 逻辑推出，尚无抓包回包证据。
- **不可行项**：现有材料缺关键组件，离线自包含路径未成立。

---

## 1. 请求签名：算法在原生层，JS 只做桥接

### 1.1 请求体构造（已验证）

`data/js/index.js`（minified，124 行；字节偏移优先）：

- offset `3531246` 附近，`hyRequest.postIt`：
  - `s=[{r:e,params:Object.assign({},a,t)}]`
  - `l=JSON.stringify(s)`
  - `c=gBase64$1.encode(l)`
  - `u=String(Date.now())`
  - `o=await etsSignatureAdapter.signBody({body:c,time:u},...)`
  - 发送体：`{body:c, head:{version:HEAD_VERSION, sign:o.sign, pid:o.pid, time:u, time_second:Number(u)}}`
- `HEAD_VERSION="1.0"`：offset `737364`（line 35）和 `3532470`（line 124）。
- 全局附加参数：`sign_response:1, sn:"test", system:4, global_client_version:envConfig("VITE_CLIENT_VERSION")`，有 token 时附 `token`。

### 1.2 签名适配器（已验证）

`data/js/index.js` offset `3526932` 起（line 124）：

- `SIGN_PATTERN=/^[a-f\d]{32}$/i`
- `V1_PID="grlx"`：offset `3526976`
- `SIGN_ATTEMPTS=3`
- `CALL_TIMEOUT=1200`
- `parseV2SignResult(e)` 要求原生返回 JSON：`{pid, sign_version:"2", key_id, sign}`，`sign` 必须匹配 `SIGN_PATTERN`。
- `class EtsSignatureAdapter`：
  - 先探测 `encode_api_body_v2`；
  - 有有效 v2 结果则用 `protocol="v2"`；
  - 否则回退 v1：`encode_api_body`，取 32 位 hex 作为 `sign`，`pid` 固定 `grlx`；
  - `signResponse` 对应 `encode_api_resp_v2` / `encode_api_resp`。

### 1.3 原生桥（已验证）

`data/js/etshelper.js`（单行文件，3943 字节）：

- offset `2878`：`encode_api_body_v2` 方法名；offset `2919`：调用 `s(this,"encode_api_body_v2",e,a)`。
- 通用桥函数 offset `608`：`i=setTimeout(function(){o("")},800)`；offset `629`：`cef.message.sendMessage(c,"EtsHelper",s,JSON.stringify(a))`。
- 也就是说，签名输入是 `{body:<base64>, time:<ms>}`，结果由 C++ 侧 `EtsHelper` 返回；JS bundle 内没有 HMAC 密钥、key_id 生成逻辑或签名代码。

### 1.4 抓包佐证（已验证）

`data/cef_calls.json`（单行，61819 字节）：

- `EtsHelper / encode_api_body_v2` 共 **20** 次调用。
- 输入结构固定为 `{"body":"<base64(JSON([{r,params}]))>","time":"<ms>"}`。
- 抓包只记录调用参数，**没有记录返回体**，所以拿不到原生返回的 `pid/sign/key_id`。

**结论**：签名算法离线复刻不可成立（分类：不可行项）。缺的是原生 `EtsHelper` 的签名实现和密钥/key_id。可行路径是运行时借 E听说自己的 `EtsHelper` 签名，或直接在页面内调用 `hyRequest.postIt`。

---

## 2. `encode_api_body_v2` 抓包里的全部 route（已验证）

来源：`data/cef_calls.json`，按记录顺序解析 20 条 `encode_api_body_v2`。第 16 条（t=`1796389220086`，base64 起始字节 offset `48315`）在抓包文件中被截断，但可从原文恢复到 `score_detail` 前部；其余 19 条完整可解析。

| # | t | route | 主要参数键（除公共 sign_response/sn/system/global_client_version/token 外） |
|---|---|---|---|
| 0 | 1796389208264 | `m/homework/set-use-time` | version, correct, use_time, resource_id, homework_id |
| 1 | 1796389208507 | `g/homework/checkstart` | homework_id |
| 2 | 1796389208507 | `/m/homework/info` | resource_id, homework_id, first_column_id, version, pk, source |
| 3 | 1796389208521 | `g/homework/list` | version, parent_account_id, offset, status, get_all_count, limit, get_to_do_count, get_to_overtime_count, check_pass, show_old_homework, get_audio_task, use_https, use_homework_privilege |
| 4 | 1796389208703 | `g/homework/list` | version, parent_account_id, check_pass, get_audio_task, homework_id, use_https, use_homework_privilege |
| 5 | 1796389209017 | `g/set/ppr-res` | batch |
| 6 | 1796389209112 | `/g/set/mark-txt` | question, use_https |
| 7 | 1796389209884 | `g/homework/checkstart` | homework_id |
| 8 | 1796389209884 | `/m/homework/info` | resource_id, homework_id, first_column_id, version, pk, source |
| 9 | 1796389210033 | `g/homework/list` | version, parent_account_id, check_pass, get_audio_task, homework_id, use_https, use_homework_privilege |
| 10 | 1796389210245 | `g/set/ppr-res` | batch |
| 11 | 1796389210282 | `/g/set/mark-txt` | question, use_https |
| 12 | 1796389211098 | `/m/set/reset-score-v2` | version, resource_id, set_id, exam_id, homework_id |
| 13 | 1796389211402 | `m/mistake/check` | entity_id, composition_id, question_id, parent_account_id, item_id, item_type, source |
| 14 | 1796389212182 | `g/evaluation/precheck/config` | checkToken, client, area_id（无 token） |
| 15 | 1796389215553 | `p1/student/ability/sls/slsAppConfig` | 无额外参数 |
| 16 | 1796389220086 | `/m/audio/sync-v2` | 恢复的字段见下节；抓包 base64 在 offset `48315` 截断 |
| 17 | 1796389220402 | `m/mistake/update` | homework_id, set_id, exam_id, mistake_id, combination_id, composition_id, type, resource_id, entity_id, source, item_id, item_type, item_orders, sync |
| 18 | 1796389220401 | `m/homework/set-use-time` | version, correct, use_time, resource_id, homework_id |
| 19 | 1796389220447 | `g/homework/list` | version, parent_account_id, homework_id, limit, check_pass, show_old_homework, use_https, use_homework_privilege |

`reset-score-v2` 完整参数（`data/cef_calls.json`，b64 offset `13166`，t=`1796389211098`）：

```json
[{"r":"/m/set/reset-score-v2","params":{
  "sign_response":1,"sn":"test","system":4,
  "global_client_version":"5.7.9",
  "token":"YOUR_TOKEN...",
  "version":"2","resource_id":"239","set_id":"841930",
  "exam_id":null,"homework_id":"114590831"
}}]
```

注意：`reset-score-v2` 是整套/作业级重置，不是单题写分。写分走 `sync-v2`。

---

## 3. OSS STS 凭证与上传链路

### 3.1 STS 获取（已验证）

`data/js/index.js` line 45，offset `1051547`：

```js
requestOssEvaluateUploadStsToken = async(e=!0)=>
  hyRequest.postIt("p1/student/config/config/ossEvaluateUploadStsToken",{},e)
requestStsToken = async(e=!0)=>
  hyRequest.postIt("p1/student/config/config/STSToken",{},e)
```

line 124，offset `3585212` 附近 `useAppOssStore`：

- `requestOssEvaluateUploadStsToken(!1)` 返回 `r`；
- 校验 `0==r?.code`、`i?.upload?.securityToken`、`hasUploadPaths(i)`；
- 有效字段：`upload.cname`、`mp3Path`、`xmlPath`、`spxPath`、`upload.accessKeyId`、`upload.accessKeySecret`、`upload.securityToken`、`upload.bucket`、`upload.endpoint`、`upload.prefix`、`upload.expiration`、`timeout`；
- 缓存判定 `isCredentialUsable` 用 `validUntil`。

### 3.2 上传文件构造（已验证）

`data/js/index.js` line 103，offset `2525000` 起 `useRecordUpload`：

- `getPreUrl(e)`：取 `mp3Path/xmlPath/spxPath`，`s=getFileNameWithExt(e)`，`c=prefix+s`，`u=cname+"/"+c`。
- `uploadRecordAudio(e,t)`：上传 mp3，并检查同名 `.spx` 或 `e+".spx"` 是否存在；存在才一并上传 spx。
- `uploadRecordXml`：`writeXMLFile(e,t)` 生成同名 `.xml` 后上传。

`data/js/index.js` line 103，offset `2529192` `uploadOnce` / offset `2530869` `generateOssSignature`：

```js
const {accessKeyId,securityToken,bucket,endpoint,prefix}=o?.upload
generateOssSignature(filename, config, fixedKey)
  policy = base64(JSON.stringify({
    expiration,
    conditions:[["content-length-range",0,524288e3],
                ["eq","$bucket",bucket],
                ["eq","$key",key]]
  }))
  signature = base64(HmacSHA1(policy, accessKeySecret))
url = `${prefix}${bucket}.${endpoint}`
表单: {OSSAccessKeyId, policy, signature,
       "x-oss-security-token":securityToken,
       "x-oss-object-acl":"public-read",
       key, localFile, url, submit:"Submit",
       success_action_status:200}
```

`data/cef_calls.json` 有 3 次 `HttpHelper/upload`（t=`1796389219863/1796389220013/1796389220186`），分别对应 mp3、speex、xml：

- key（节选）：`ugc/evaluate/mp3/middleApp/pc/2026/12/04/12877839/public_830e19da4b5b423fad9db263b6a095d7_1796389212181.mp3`
- spx：`ugc/evaluate/speex/.../public_..._1796389212181.mp3.spx`
- xml：`ugc/evaluate/xml/.../public_..._1796389212181.xml`
- 表单里能看到 `OSSAccessKeyId=STS.Na7mD5M8JkSLvK3doSg3fk5Hb`、`policy`、`signature`、`x-oss-security-token`。

**结论**：OSS 签名算法本身在 JS 中，代码可复刻；但 `accessKeySecret` 来自服务端 STS 返回，抓包里只有 policy+signature，不可反推。每次上传都要实时请求 STS。该 STS 请求本身走 `hyRequest.postIt`，仍依赖原生签名。

### 3.3 上传结果 URL（已验证）

`data/cef_calls.json` offset `48315` 起被截断的 `/m/audio/sync-v2` 记录恢复后可见：

```json
"upload_file_url":"https://ets60.ets100.com/ugc/evaluate/mp3/middleApp/pc/2026/12/04/12877839/public_830e19da4b5b423fad9db263b6a095d7_1796389212181.mp3",
"spx_file_url":"https://ets60.ets100.com/ugc/evaluate/speex/middleApp/pc/2026/12/04/12877839/public_830e19da4b5b423fad9db263b6a095d7_1796389212181.mp3.spx",
"detail_file_url":"https://ets60.ets100.com/ugc/evaluate/xml/middleApp/pc/2026/12/04/12877839/public_830e19da4b5b423fad9db263b6a095d7_1796389212181.xml"
```

与 `getPreUrl` 的拼接规则一致。

---

## 4. 分数写回：`m/audio/sync-v2` 是真正的写分接口

### 4.1 写分代码（已验证）

`data/js/index.js` line 103，offset `2485318`：

```js
const requestAnswerLogs = async(e,t=!0)=>{
  const {ecardInfo:n}=useUserInfoStore$1();
  const {first_column_id:o,question_type_score:i}=e;
  let a={};
  try { a = typeof e.score_detail==="string" ? JSON.parse(e.score_detail) : e.score_detail } catch {}
  const {total_score_init:s,total_score:l}=a||{}, c=s||l;
  const u=await useSpecialStore().getColumnsNeed125(o);
  u && n?.rate_scale && c && i && (e.real_score=scoreFormatter_125(i/5*c));
  const d=u ? n?.rate_scale : void 0;
  a.rate_scale=d||0;
  delete a.total_score_init, delete a.xml_score,
  delete a.question_type_score, delete a.is_rejected,
  delete a.except_info, delete a.first_column_id;
  e.score_detail=JSON.stringify(a);
  const f=Object.assign(e,{rate_scale:d,graduation:p,client_time:currentTimestampToDate(),
                           mark_service:1,version:"2"});
  const h=beforeSubmitFreeze(f); if(h) await h;
  return hyRequest.postIt("/m/audio/sync-v2",Object.assign(f),t)
}
```

`requestResetScore`（offset `2486259`）：

```js
requestResetScore = async(e={})=>
  hyRequest.postIt("/m/set/reset-score-v2",{version:"2",...e})
```

`PATH_SYNC_V2="m/audio/sync-v2"`：offset `2455329`（line 103）。

### 4.2 本地重评结果写回（已验证）

`data/js/index.js` line 124，offset `3497522` `submitRescored`：

- `scorePatchOf(e)` 覆盖字段：`score, real_score, score_detail, upload_file_id, upload_file_url, spx_file_url, detail_file_id, detail_file_url, mark_trace_id`。
- `submitBaseOf(e)` 从 IndexedDB item 的 `extra.submitTemplate` 或冻结的 `submitBodyJson` 取底稿。
- `submitRescored` 合并后 `n.submit(i)`；`n.submit` 即 `requestAnswerLogs` → `/m/audio/sync-v2`。

### 4.3 调用顺序（推断，有抓包时间序列支持）

`data/cef_calls.json`：

1. t=`1796389211098`：`/m/set/reset-score-v2`，重置整套分数；
2. t=`1796389212175`：`soundhelper/init`；
3. t=`1796389212182`：`soundhelper/record`，参数 `recordTime:1800, filePath:"D:\\ETS\\soundfiles\\public_830e19da4b5b423fad9db263b6a095d7_1796389212181.mp3", dataStreamType:"spx", spxQuality:"10", saveSpxFile:1`；
4. t=`1796389215249`：`soundhelper/stop`；
5. t=`1796389219863/1796389220013/1796389220186`：三次 OSS 上传 mp3/spx/xml；
6. t=`1796389220086`：`/m/audio/sync-v2`（记录截断，但参数已恢复主体）。

这是“重置 → 录音/评测 → 上传三件套 → sync-v2 写回”的完整重评链路。

---

## 5. 原文 mp3 直接走重评的可行性判断

### 已验证

- 用户提供的实测事实：原文音频提交返回 `is_rejected=true total_score=0 reject_type=128`。
- `data/js/index.js` line 103 offset `2485318`：`requestAnswerLogs` 会删除 `score_detail.is_rejected` 等字段后把 `score_detail` 写入 `sync-v2`，所以拒绝结果也会被写回。
- `data/js/index.js` line 124 offset `3497522`：本地重评的 `submitRescored` 走同一 `sync-v2` 写分路径。
- `data/js/index.js` line 103 offset `2527375/2527523`：`uploadRecordXml/uploadRecordAudio` 需 mp3 + 可选 spx + xml；spx 不存在时 `uploadRecordAudio` 只上传 mp3。

### 推断

- 链路可跑通：用页面内 `hyRequest.postIt` 可完成 STS、上传、sync-v2，全程由 E听说原生签名。
- 服务端/评测引擎会对“原文音频”判为拒绝（reject_type=128），因此最终 `score` 是 0 或无效分。这是评分源头的判定，不是写分接口的问题。

### 结论

- **HTTP/OSS/写分链路可复刻（运行时借原生签名）**。
- **原文 mp3 直接拿有效分：不可行**。整条链路跑完得到的是 `is_rejected=true / total_score=0 / reject_type=128` 的已拒绝结果。
- 若要拿到有效分，必须在评测入口解决 spx 加密封装/原生录音替代问题（属线②范围）；本线未提供可用的 `soundhelper.convertfile` 参数，也未在 bundle 找到对应算法。

---

## 6. 缺失组件清单（精确）

| 组件 | 状态 | 证据 / 说明 |
|---|---|---|
| 原生签名实现与密钥/key_id | **不可离线复刻** | `data/js/etshelper.js` offset `2878/608/629` 只做 `cef.message.sendMessage`；`data/js/index.js` offset `3526932` 起只有 v1 pid `grlx` 与 32 位 hex 校验；bundle 无 HMAC key。`data/cef_calls.json` 无签名返回值。 |
| `encode_api_body_v2` 返回体（pid/sign/key_id） | **缺失** | `data/cef_calls.json` 20 条调用仅记录 params，无 callback 结果。v2 是否实际启用属推断。 |
| STS `accessKeySecret` | **缺失，需实时获取** | `data/cef_calls.json` 3 次 `HttpHelper/upload` 只有 policy/signature/token，secret 不可反推；`data/js/index.js` offset `2530869` 使用 `upload.accessKeySecret`。 |
| 单题写分专用接口 | **未找到** | `reset-score-v2` 抓包参数是作业级；写分唯一路径是 `/m/audio/sync-v2`（offset `2486134`）。 |
| spx 加密封装 / `soundhelper.convertfile` 参数 | **本线未找到** | `data/js/index.js` 未出现 `convertfile` 实现；抓包只有 `soundhelper/record` 自动生成 `.mp3.spx`。 |
| `reject_type=128` 的服务端放行条件 | **未找到** | JS 只有本地错误码规则处理；无服务端判定逻辑或白名单参数。 |

---

## 7. 可落地的最小复刻路径（运行时方案）

1. 在 E听说页面内调用 `hyRequest.postIt("p1/student/config/config/ossEvaluateUploadStsToken", {}, false)`，由 `EtsHelper.encode_api_body_v2` 签名。
2. 用返回的 `upload` 配置，按 `generateOssSignature` 生成 policy/signature，上传 mp3、xml；（spx 仅在存在时上传）。
3. 组装 `sync-v2` 参数：至少 `resource_id, entity_id, order, score, real_score, score_detail, upload_file_url, spx_file_url, detail_file_url, mark_trace_id, client_time, mark_service:1, version:"2"`，以及冻结模板里的题目/作业上下文字段。
4. 调 `hyRequest.postIt("/m/audio/sync-v2", params)` 写回。
5. 若目标是有效分，先解决线②的 spx 封装；否则结果就是拒绝分 0。

此路径依赖 E听说运行时和原生签名桥；脱开 E听说进程的自包含脚本链路不可成立。
