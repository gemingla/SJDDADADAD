# 线①报告：soundhelper/convertfile 参数调查

调查时间：2026-12-04
调查范围：`PROJECT_ROOT\data\js\*.js`、线上实际加载 bundle、抓包 `data/cef_calls.json`、CDP 运行时实测
约束遵守：只改本线文件（`data/line1/`、`line1_*.py`、`data/report_line1.md`）；每条结论带证据；区分已验证/推断/无法实现。

---

## 一句话结论

**找不到 `convertfile` 的确切参数 schema——因为它在整个 E听说 前端 bundle 里只有定义、没有任何业务调用点（死代码），本线目标「mp3 转 spx」根本不走它。已验证的加密路径是 `soundhelper/record` + `saveSpxFile:1`，但那是实时录音接口，把现成 mp3 喂进去只会得到空 spx。**

---

## 1. 已验证：`convertfile` 在 bundle 中只有定义、无调用

### 1.1 本地抓包副本 `data/js/sndhelper.js`
- 第 1 行（单文件 bundle），字符偏移 7079 / 字节偏移 7079：
  ```
  convert(e,a){let s=cef.message.createGuid()+"@convert",c=this;
    cef.message.setMessageCallback(s,function(e){...}),
    e.id=c.__uid,
    cef.message.sendMessage(s,"soundhelper","convertfile",JSON.stringify(e))}
  ```
  即 `SndHelper.convert(paramsObj, callback)` → 底层 `cef.message.sendMessage(guid, "soundhelper", "convertfile", JSON.stringify({...paramsObj, id: this.__uid}))`。
- `sndhelper.js` 全文搜 `convertfile` 仅此 1 处（定义处），`\.convert\(` 0 处。

### 1.2 线上实际加载 bundle
页面实际脚本（CDP 读 `document.querySelectorAll('script')`）：
- `https://statics.ets100.com/ets-student-pc-web/assets/index-438fb852.js`
- `https://statics.ets100.com/ets-student-pc-web/plugins/stic/sndhelper_8ddeb3d7.js`

下载到 `data/line1/index_live.js`（3,641,223 bytes，与本地 `data/js/index.js` 字节数一致）和 `data/line1/sndhelper_live.js`（8,033 bytes）。
用 `line1_scan.py` 全文正则扫描：
- `index_live.js`：`convertfile` 命中 **0**；`\.convert\(` 命中 3 处但均为无关代码（埋点 `c.convert()` @char 1289534 / byte 1291926；BigInteger 模运算 `r.convert(this)` @char 2220129、2225911）。
- `sndhelper_live.js`：`convertfile` 命中 **1**（定义，byte 7297），`\.convert\(` 命中 0。
- `filehelper_live.js`：`convertfile` 命中 0。

**结论（已验证）**：当前版本的 E听说 PC 前端从不调用 `soundhelper/convertfile`。`SndHelper.convert()` 是随 SDK 打进来的死方法。

### 1.3 抓包证据
`data/cef_calls.json`（227 条原生调用）中 `soundhelper` 模块方法分布：
```
destroy 1, init 1, record 1, stop 1, convertfile 0
```
`line1` 实测前该抓包已覆盖一次完整朗读流程，没有 `convertfile`。

---

## 2. 已验证：所有猜测参数均返回空成功、不产文件

用 `line1_convert.py --record` 在 CDP 页面里对 `soundhelper/convertfile` 连发 9 组参数（完整代码见脚本 `JS_TEST`），全部返回：
```json
{"data":"","errorCode":0,"errorMsg":"","flag":0}
```
且没有生成 `.spx`。已排除的字段假设：
- `filePath`+`targetPath`+`format:'spx'`
- `src`/`dst`
- `srcFile`/`dstFile`
- `from`/`to`
- `inputFile`/`outputFile`
- `filePath`+`savePath`+`dataStreamType:'spx'`
- `filePath`(目标)+`sourceFile`+`format`+`quality`
- `oldFilePath`/`newFilePath`/`format`/`spxQuality`
- `srcFilePath`/`destFilePath`/`dataStreamType`/`spxQuality`

**注意**：这些参数本身没有任何 bundle 证据支撑，属于穷举猜测；返回 `errorCode:0, flag:0` 恰好是「原生没识别这个调用模式、静默 no-op」的特征，不能据此反推字段。

---

## 3. 已验证：真正的 spx 生成路径是 record + saveSpxFile，但只编码实时录音

### 3.1 前端构造 record 参数（线上 bundle）
`data/line1/index_live.js` char 3379510 / byte 3389981：
```js
const j = {recordTime: D, filePath: O, dataStreamType: g};
"spx" == g && (j.spxQuality = h, j.saveSpxFile = 1);
```
相邻常量：
- char 3370090 / byte 3380121：`const h="10", g=r.isSpeexMode?"spx":void 0, m=r.isSpeexMode;`
- `SPX_QUALITY="10"` @char 3455467 / byte 3467909
- `DefaultRecordFile.suffix=".mp3"` @char 2509943 / byte 2515996
- `EXE_PATH` 经 CDP 实测 = `D:\ETS`（`cef.message.getExePath()`）
- filePath 模板 @char 3378817 / byte 3389288：
  ```js
  R = "spx"==g ? DefaultRecordFile.suffix : ".wav"   // 即 ".mp3"
  O = `${a}public_${uuid}_${Date.now()}${R}`          // a = D:\ETS\soundfiles\
  ```
抓包实测参数 `data/cef_calls.json` 中 `soundhelper/record`：
```json
{"recordTime":1800,"filePath":"D:\\ETS\\soundfiles\\public_...mp3",
 "dataStreamType":"spx","spxQuality":"10","saveSpxFile":1,"id":"DBA2944B-..."}
```

### 3.2 CDP 实测验证
脚本：`line1_convert.py --record`（9 组 convertfile 猜测 + init + record + stop）与 `line1_record_probe.py`。

`record` 调用返回 `record ok.`，`stop` 返回 `stop ok.`，`init` 返回 `errorCode:0`。但：
- 把已有 mp3 复制到目标路径后立刻 `record` + `stop`：`D:\ETS\soundfiles\line1_test.mp3.spx` 生成但 **0 字节**。
- 用 `recordTime:2`、不主动 stop、监听 `recordend` 回调：回调返回 `{"time_len":2,"media_stop":0}`，自然结束后 `.spx` 为 **1060 字节**（2 秒静音编码结果）。

**已验证事实**：`record` 启动的是**实时麦克风录音+编码**，`saveSpxFile:1` 让原生边录边写 `filePath + ".spx"`。它不读取 `filePath` 指向的已有文件。`recordTime` 是录音秒数，结束后原生才落盘完整 spx。

### 3.3 `getAudioFormatFilePath` 只是查找，不转换
`data/line1/index_live.js` char 2521416 / byte 2527811 全文：
```js
async function getAudioFormatFilePath(e,t){
  try{
    const n=stripAudioSuffix(getFileNameWithExt(e)),
          r=`${EXE_PATH}\\soundfiles\\${n}`,
          o=replacePathSeparator(`${r}${t}`),                    // e.g. xxx.spx
          i=replacePathSeparator(`${r}${DefaultRecordFile.suffix}${t}`), // xxx.mp3.spx
          a=await FileUtils.existfileorfloder(o),
          s=await FileUtils.existfileorfloder(i);
    if(!a&&!s){ const e=replacePathSeparator(`${r}${t.includes("mp3")?".wav":DefaultRecordFile.suffix}`);
                return Promise.resolve(e) }   // 都不存在 → 返回 wav/mp3 占位路径
    return Promise.resolve(a?o:i)             // 存在则返回已生成的文件路径
  } catch(e3){ return Promise.resolve(e) }
}
```
调用点：
- char 3383328 / byte 3393967 `evaluateAudioFile()`：`i=await getAudioFormatFilePath(i,".spx"); a=i.includes(".spx"); a&&(t.spxQuality=h); t.isSpeex=a`
- char 3455917 / byte 3468359 `evaluateFile()`：`a=await getAudioFormatFilePath(a,".spx"); o.isSpeex=a.includes(".spx"); o.isSpeex&&(o.spxQuality=SPX_QUALITY)`

**已验证**：这个函数只做「按文件名在 `D:\ETS\soundfiles\` 下找 `xxx.spx` 或 `xxx.mp3.spx`，找不到就回退 wav/mp3」。它不调用任何 CEF 转换方法。因此「让本地 mp3 变成带 E听说封装的 spx」这一步在前端里根本没有对应实现——spx 只由录音原生流程产生。

### 3.4 搜 convertMp3ToSpx / createEventHook / OnlineSoundHelper
- `convertMp3ToSpx`：0 命中（本地与线上 bundle 都没有）。
- `createEventHook`：19 命中，全是 VueUse 通用事件钩子，与音频转换无关。
- `OnlineSoundHelper`：`index_live.js` char 3362598 / byte 3372389 定义；char 3370392（useRecorder）、3387785（useSound）实例化。它是播放辅助类，包含一个 `SoundHelperIns`（`LocalSoundHelper`/`OnlineSoundHelper`），方法为 `loadfile/play/stop/destroy` 等，无 mp3→spx 转换逻辑。

---

## 4. 无法实现 / 本线范围内找不到

1. **`convertfile` 的确切参数 schema：找不到。** bundle 中无调用点，bundle 和抓包中无字段构造痕迹。任何字段名都是猜测，禁止写成事实。
2. **把现成 mp3 直接交给 `convertfile` 转成合法 spx：当前证据下走不通。** 9 组参数实测均为 no-op。
3. **把现成 mp3 交给 `record` 转 spx：走不通。** 实测证明 `record` 只编码实时输入；预置 mp3 得到 0 字节 spx。
4. **`convertfile` 可能的真实用途（推断，非事实）**：可能是 SDK 内部把 `aqcwavfile`/`combineandconvertwavtomp3` 产出的临时 wav 转成其他格式，或给另一条产品线的遗留接口；现有 bundle 无法证明。

---

## 5. 给主线的可操作结论

- 「快速清理」目标依赖的「本地朗读原文音频 → E听说 自己加密成 spx」这一步，**不是通过 convertfile 完成的，前端当前版本没有现成入口**。
- 已验证的 spx 产生条件：原生 `soundhelper/record` 且 `dataStreamType:'spx'`、`spxQuality:'10'`、`saveSpxFile:1`，必须有音频输入流并自然结束。
- 下一步若要继续，需要换线：逆向原生 `soundhelper` 模块（`ETSShell.exe`/插件 DLL）寻找真正的「文件→spx」导出函数，或走主线已知的「上传 mp3/spx/xml 到 OSS + m/set/reset-score-v2」路径（后者已由其他线覆盖）。
- 本线所有产物路径：
  - 报告：`PROJECT_ROOT\data\report_line1.md`
  - 脚本：`PROJECT_ROOT\line1_convert.py`、`line1_record_probe.py`、`line1_introspect*.py`、`line1_scan.py`、`line1_extract*.py`、`line1_fetch_bundles.py`
  - 下载 bundle：`PROJECT_ROOT\data\line1\`
