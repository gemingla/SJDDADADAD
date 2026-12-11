# 线④报告：`is_rejected=true` 触发条件与可调参数

调查时间：2026-12-04
调查范围：`data/ise_result_final.xml`、`data/ise_result.xml`、`data/ise_frames3.json`、`data/js/index.js`、`felocal/ise.py`
约束遵守：只写本线输出文件 `data/report_line4.md`；每条结论附文件路径 + 行号/字节偏移/抓包字段；区分「已验证 / 推断 / 找不到」。

---

## 0. 精简结论

- **已验证：本次拒判的直接原因是 ISE 引擎返回的 XML 根元素同时带 `except_info="28676"` 与 `is_rejected="true"`，并且 `total_score="0.000000"`。前端把 28676 解释为 `Nonsense`。**
- **已验证：28676 属于内容类异常，不是 bundle 中列出的环境异常（静音/低音量/噪声/时长过短）。**
- **已验证：原文音频提交仍被拒，不是因为文本不匹配。文本确实对齐：根 `content` 与所有 sentence `content` 一致，根 `word_count="380"`；但 `end_pos` 从正常结果的 391 掉到 80，且 `words_per_min="0.000000"`、`word_count` 停留在 380、`beg_pos/end_pos` 在所有句子和单词上全是 0。**
- **推断（高置信）：引擎看到的是「文本已知、但音频没有被当作有效发音流解码/对齐」，所以判为 Nonsense；最可能是提交给引擎的音频载荷不符合 engine 期望的逐帧 speex 格式或有效音频时长不足，而不是原文内容错了。**
- **已验证：bundle 里存在客户端侧可调开关 `pc_accept_reject_score` 与 `ignore_28707_error`，但它们只能改变前端如何采信/归零分数，不能让云端的 `is_rejected` 变成 false。**
- **找不到：ISE 请求中没有 `score_pattern` 字段，也没有 `strict` 开关可下发；`score_pattern="strict"` 是结果 XML 的属性，bundle 中无写入或读取该字段的逻辑。**

---

## 1. 原始重放结果中的 reject 字段

证据文件：`PROJECT_ROOT\data\ise_result_final.xml`

### 1.1 根元素字段（`data/ise_result_final.xml:5`，字节偏移 73 起）

| 字段 | 值 | 证据位置 |
| --- | --- | --- |
| `except_info` | `28676` | 第 5 行，字节偏移 2381：`except_info="28676"` |
| `reject_type` | `128` | 第 5 行，字节偏移 2496：`reject_type="128"` |
| `is_rejected` | `true` | 第 5 行，字节偏移 2477：`is_rejected="true"` |
| `words_per_min` | `0.000000` | 第 5 行，字节偏移 2700：`words_per_min="0.000000"` |
| `word_count` | `380` | 第 5 行，字节偏移 2683：`word_count="380"` |
| `total_score` | `0.000000` | 第 5 行 |
| `accuracy_score` | `0.000000` | 第 5 行 |
| `fluency_score` | `0.000000` | 第 5 行 |
| `standard_score` | `0.000000` | 第 5 行 |
| `integrity_score` | `0.000000` | 第 5 行 |
| `score_pattern` | `strict` | 第 5 行，字节偏移 2550：`score_pattern="strict"` |
| `end_pos` | `80` | 第 5 行，字节偏移 2368：`end_pos="80"` |

全文统计（已验证）：
- `except_info` 1 次，仅第 5 行；
- `reject_type` 1 次，仅第 5 行；
- `is_rejected` 1 次，仅第 5 行；
- `words_per_min` 1 次，仅第 5 行；
- `word_count` 22 次：根 1 次 + 21 个 sentence；
- `perr_msg` 1372 次，首第 9 行、末第 3242 行；取值集合唯一为 `1`；
- `serr_msg` 533 次，首第 8 行、末第 3237 行；取值集合唯一为 `1`；
- `dp_message` 1752 次，首第 7 行、末第 3242 行；取值集合唯一为 `16`。

这些逐音素/音节/单词错误码全是一致的兜底值：`perr_msg="1" serr_msg="1" dp_message="16" werr_msg="1"`，且每个 phone 的 `phone_error_prob="0.990000"`，`syll_score="0.050000"`，`beg_pos="0" end_pos="0"`。这说明引擎没有把音频帧对齐到具体词/音素，而不是逐词 recognition 分数低。

### 1.2 与未归零结果对比（`data/ise_result.xml:5`）

| 字段 | `ise_result.xml` | `ise_result_final.xml` |
| --- | --- | --- |
| `except_info` | `28676` | `28676` |
| `reject_type` | `128` | `128` |
| `is_rejected` | `true` | `true` |
| `score_pattern` | `strict` | `strict` |
| `end_pos` | `391` | `80` |
| `total_score` | `0.033841` | `0.000000` |
| `accuracy_score` | `1.048548` | `0.000000` |
| `fluency_score` | `2.047726` | `0.000000` |
| `standard_score` | `1.451278` | `0.000000` |
| `integrity_score` | `0.118421` | `0.000000` |

**已验证**：两次都返回 `is_rejected=true/reject_type=128/except_info=28676`。区别只是第一次有非零 raw score 与 `end_pos=391`，第二次被归零且 `end_pos=80`。因此「是否拒判」在引擎侧已经确定，前端归零规则只是后处理。

---

## 2. bundle 对 28676 / reject 的解释

证据文件：`PROJECT_ROOT\data\js\index.js`（单行很长，共 125 行；下面给行号 + 行内字符偏移）

### 2.1 28676 = Nonsense（已验证）

`index.js:45`，字符偏移约 167690–167830：

```js
e[e.NoSpeechOrLowVolume=28673]="NoSpeechOrLowVolume",
e[e.Nonsense=28676]="Nonsense",
e[e.Abnormal=28678]="Abnormal",
e[e.LowSNR=28680]="LowSNR",
e[e.Clipped=28690]="Clipped",
e[e.NoAudioInput=28689]="NoAudioInput",
e[e.IgnorableException=28707]="IgnorableException"
```

同一个 enum 在 `index.js:124` 的 `REJECT_EXCEPT_CODES` 中被引用。

### 2.2 环境类 vs 内容类（已验证）

`index.js:103`，字符偏移约 205680–206250：

```js
const RejectKind={ENV:"env",CONTENT:"content"},
REJECT_ENV_CODE_TEXT={28673:"silent",28689:"silent",28680:"noisy",28709:"noisy",28692:"short"};
function classifyReject(e,t){
  return e ? (null!=t && Object.prototype.hasOwnProperty.call(REJECT_ENV_CODE_TEXT,String(t)) ? RejectKind.ENV : RejectKind.CONTENT) : null
}
const ENGINE_DIRECT_REJECT_CODE=28673,
ZEROING_EXCEPT_CODES=[28673,28676,28678,28707];
function readReject(e,t){
  if(t){
    const e=Number(t.except_info??0),
    n=1===Number(t.is_rejected??0)||ZEROING_EXCEPT_CODES.includes(e)||Object.prototype.hasOwnProperty.call(REJECT_ENV_CODE_TEXT,String(e)),
    r=0===Number(t.total_score??0);
    return n&&r?{isReject:!0,rejectCode:e>0?e:null}:{isReject:!1,rejectCode:null}
  }
  ...
}
```

结论：
- 28676 不在 `REJECT_ENV_CODE_TEXT` 中，所以 `classifyReject(true, 28676)` 返回 `content`；
- `readReject` 把 `is_rejected=1`、28676 和 `total_score=0` 组合判为最终拒判。

### 2.3 前端归零/吞掉 reject 规则（已验证）

`index.js:124`，字符偏移约 94090–94900：

```js
const ENGINE_ZERO_CODES=[ENGINE_CODE.Silent,ENGINE_CODE.NoData,ENGINE_CODE.LowVolume],
REJECT_EXCEPT_CODES=[ExceptInfo.NoSpeechOrLowVolume,ExceptInfo.Nonsense,ExceptInfo.Abnormal];
function applyErrorCodeRules(e,t,n){
  const r=String(e?.engine_code??"");
  if(r&&ENGINE_ZERO_CODES.includes(r)) return {shouldZero:!0,ignoreReject:!1,hitRule:1};
  const o=Number(t?.except_info??0),i=1===Number(t?.is_rejected??0);
  if(o===ExceptInfo.IgnorableException)
    return {shouldZero:!("1"===String(n?.ignore_28707_error??"")),ignoreReject:!1,hitRule:2};
  if(i||REJECT_EXCEPT_CODES.includes(o)){
    const e=parseFloat(String(n?.pc_accept_reject_score??"0"))||0;
    return (parseFloat(String(t?.total_score??0))||0)<=e
      ? {shouldZero:!0,ignoreReject:!1,hitRule:3}
      : {shouldZero:!1,ignoreReject:!0,hitRule:3}
  }
  return {shouldZero:!1,ignoreReject:!1,hitRule:0}
}
```

解释：
- 28676 命中 `REJECT_EXCEPT_CODES`（`Nonsense`）；
- 若 `total_score <= pc_accept_reject_score`（默认 `0`），前端主动归零；
- 若 `total_score > pc_accept_reject_score`，前端 `ignoreReject=true`，即「保留分数但忽略拒判」。
- 这条逻辑只是客户端采信策略：XML 里的 `reject_type=128/is_rejected=true` 仍是云端返回事实，上传重评服务仍可能据此拒判。

---

## 3. 为什么原文音频仍然被拒

### 3.1 排除「文本不匹配」（已验证）

- `data/ise_result_final.xml:5` 的根 `content` 与题目原文全文一致；
- 21 个 sentence 的 `content` 都是原文的子串，例如第 6 行 `environment and pollution ... noticed some plastic`、第 2733 行 `'so my love for the beach and my passion for the environment just grew and blossomed`、第 3207 行 `every little thing helps`；
- 根 `word_count="380"` 与 `ise_result.xml` 完全一致；
- 所有 word/syll/phone 节点都在原文本范围内（虽然位置全是 0）。

如果引擎因为「音频念的文字和提交文本不一致」触发 Nonsense，通常应看到非零对齐位置和部分识别词；这里全部为 0，不符合文本错配。

### 3.2 证据指向「音频载荷/时序没有被解析为有效朗读」（已验证 + 推断）

已验证事实：
1. `data/ise_frames3.json:1`（整个 JSON 在 1 行）记录 37 帧：首帧 `off=5520 len=901`，后续 35 帧为 `prefix 2A D4, len=224`，末帧 `len=21`，`prefix 2A 0A`。
2. 首帧 protobuf 字段解析（按 `felocal/ise.py:315-354` 的 schema）：
   - f2 `language="en"`；
   - f3 `paper=""`（真实首帧里原文为空，证据：首帧 ASCII 中 `read_chapter@735` 后紧跟空长度）；
   - f4 `encrypt=true`；
   - f5 `audioData` 212 bytes；
   - f6 `sampleRate=16000`；
   - f7 `format="speex"`；
   - f8 `endFlag=false`；
   - f9 `isPsc=false`；
   - f10 `topicType=0`；
   - f11 engineParam：`category=read_chapter, paperId=..., region="", group="", parsePaper=false, audioStorage=true, resultStorage=true`；
   - f12 `content=""`；
   - f13 `aioeFlag=3`。
3. 35 个音频帧中每一帧末尾都还有 ASCII `speex`（`data/ise_frames3.json` 帧 1–35， ASCII 偏移 217），也就是客户端重发/依赖 engine 按该标记切帧。
4. `felocal/ise.py:294-312` 的 `build_audio_frame()` 只发 `audioData(5)` 与 `endFlag(8)`，不发 `format="speex"`。如果重放实现按这个函数构造帧，就与真实抓包不一致。
5. `data/ise_result_final.xml` 中 `end_pos=80`，而 `ise_result.xml` 中 `end_pos=391`；最终文件所有 sentence/word/syll/phone 的 `beg_pos/end_pos` 均为 `0`。

推断（高置信）：引擎确实收到了请求并返回 XML，但没有把喂进去的音频当成 380 词原文的有效发音，表现为 `Nonsense=28676`；原因是上传的音频载荷不是引擎期望的逐帧加密 speex 数据（或有效音频时长/内容过短），而不是原文不对。这里不把「具体哪一帧字节错」说成已验证，因为现有抓包没有解出 spx 的加密封装。

---

## 4. 可调参数盘点

### 4.1 请求字段（已验证存在，但能否改变 reject 未实测）

`data/js/index.js:45` 字符偏移约 157089–157240，以及 `felocal/ise.py:315-337`：

| 字段 | 抓包/实现值 | 作用 | 对 28676 的影响 |
| --- | --- | --- | --- |
| `isPsc` | `false` | protobuf field 9 | bundle 未见与 reject 判定关联；推断无关 |
| `topicType` | `0` | protobuf field 10；enum 中 `0=READ_SYLLABLE,1=READ_WORD,2=READ_CHAPTER`（`index.js:45`） | 真实 `read_chapter` 请求却用 0；推断是 SDK 约定，不是严格度开关 |
| `aioeFlag` | `3` | protobuf field 13 | 未见与 reject 判定关联；推断无关 |
| `engineParam` | `category=read_chapter,paperId=...,parsePaper=false,audioStorage=true,resultStorage=true` | map<string,string> | 未见可关闭 reject 的键 |
| `content` | 真实首帧为空 | 文本 | 原文来自 paperId 绑定；不是 reject 开关 |
| `format` | `speex` | 音频格式 | 与解码强相关；若音频实际不是合法 speex，改这里也救不了 |
| `score_pattern` | 结果中 `strict` | 只在 XML 出现 | bundle 中 `score_pattern` 命中 0 次；找不到下发路径 |

### 4.2 客户端后处理开关（已验证存在）

| 开关 | 位置 | 行为 | 能否绕过云端拒判 |
| --- | --- | --- | --- |
| `pc_accept_reject_score` | `index.js:124` | 若 `total_score > 阈值`，前端 `ignoreReject=true`；否则归零 | 只影响本地展示/采信；XML 的 `is_rejected` 不变 |
| `ignore_28707_error` | `index.js:124` | 仅针对 `except_info=28707` | 对 28676 无效 |
| audio precheck 开关 | `index.js:103`, `index.js:124` | `g/evaluation/precheck/config` 下发 `audio_precheck_block_enabled` 等；`AudioPrecheckCode` 3001/3002/3003/3006 会阻断 | 属于客户端本地录音前检查；对已经产生的 ISE 28676 不是同一个判定层 |

### 4.3 明确找不到

- `score_pattern` 在 `data/js/index.js` 中命中 **0** 次；`strict` 的命中都是无关代码（路径 router 的 `strict:false`、lodash 的 `merge(...,"strict")` 等）。
- `reject_type` 在 `data/js/index.js` 中命中 **0** 次。
- 未发现任何把 `is_rejected` 改回 false 的请求参数或配置键。
- 未发现控制评测宽松度的 `isPsc/aioeFlag/topicType/score_pattern` 组合能关闭 `Nonsense` 检测。

---

## 5. 绕过/满足检测的结论

### 5.1 已验证能满足的方向

- 让引擎拿到**合法的、逐帧 speex 编码且与 paperId 绑定原文一致的朗读音频**。这是满足检测的唯一正向路径；证据是 `format="speex"`、35 帧各 224 字节、末帧 `endFlag=true`，以及现结果中 `end_pos=80/words_per_min=0` 的异常。
- 如果走 E听说 自己的 `soundhelper/record` 实时录音链路，抓包已证明会生成 `public_xxx.mp3.spx`，并同步上传 mp3/spx/xml 到 OSS 后走 `m/set/reset-score-v2`。这条线的可行性由线①/线②跟进。

### 5.2 前端侧可调整但不能真正绕过

- 提高 `pc_accept_reject_score` 并让引擎返回非零 `total_score`，可使 `applyErrorCodeRules` 返回 `ignoreReject=true`，前端不再把 reject 计入失败；但本次 `total_score=0`，且云端仍带 `is_rejected=true`，所以不能得到真实分数。
- 改 `reject_type`、`is_rejected`、`except_info` 属于伪造结果 XML；本报告不把这些当成评测分数通路。

### 5.3 无法实现（基于现有证据）

- 用「原文音频 + 当前重放帧结构」直接拿到非拒分数：实测 `is_rejected=true/total_score=0`，且端点数据全为兜底值，说明当前载荷不被 ISE 接受为有效语流。
- 通过现有 bundle 找到一个“关闭 Nonsense/strict 检测”的配置：找不到。

---

## 6. 证据索引

1. `data/ise_result_final.xml:5`：根元素全部 reject/score 字段；字节偏移 73、2368、2381、2477、2496、2550、2683、2700。
2. `data/ise_result.xml:5`：同一题目未归零结果，`end_pos=391`、`total_score=0.033841`。
3. `data/ise_result_final.xml:6-3242`：21 个 sentence、380 个 word，所有 `beg_pos/end_pos=0`；`perr_msg=1`、`serr_msg=1`、`dp_message=16`。
4. `data/ise_frames3.json:1`：37 帧；首帧 901B + 35×224B + 末帧 21B；首帧 protobuf f2/f3/f4/f5/f6/f7/f8/f9/f10/f11/f12/f13 值见 §3.2。
5. `data/js/index.js:45`：`ExceptInfo.Nonsense=28676`；protobuf schema 中 `isPsc/topicType/aioeFlag/scorePattern` 无关系。
6. `data/js/index.js:103`：`REJECT_ENV_CODE_TEXT`、`classifyReject`、`ZEROING_EXCEPT_CODES`、`readReject`。
7. `data/js/index.js:124`：`REJECT_EXCEPT_CODES`、`applyErrorCodeRules`、`pc_accept_reject_score`、`ignore_28707_error`。
8. `felocal/ise.py:271-291`：`build_engine_param()` 只有 `resultStorage=true` 默认项。
9. `felocal/ise.py:294-312`：`build_audio_frame()` 只发 field 5/8，与真实抓包的逐帧 `speex` 标记不同。
10. `felocal/ise.py:315-354`：`build_request()` 当前实现字段值与抓包首帧对照。
