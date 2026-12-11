# 线②报告：.mp3.spx 文件格式与可生成性分析

生成时间：2026-12-04 21:12 Asia/Shanghai
分析对象：科大讯飞 E听说 PC 客户端 5.7.9，安装目录 `D:\ETS`
样本：179 对 `D:\ETS\soundfiles\public_*.mp3` + 同名 `.mp3.spx`

---

## 0. 结论（先说人话）

| 问题 | 结论 | 置信度 |
|---|---|---|
| `.spx` 是标准 OggSpeex 吗？ | **不是**。179/179 样本均不以 `OggS` 开头，前 64 字节均无 `Speex` 标识。 | 已验证 |
| 是裸 Speex 吗？ | **不是标准裸 Speex**。字节头 4 字节随机变化，无 Speex 帧头（`speex_header` 应为 `Speex   ` + 版本等）。 | 已验证 |
| 是 mp3 的简单 XOR/取反/位移吗？ | **不是**。XOR 熵 7.98–7.999，无周期性；取反/reverse 均不匹配。 | 已验证 |
| 是什么？ | **E听说私有封装**：真实录音路径产生的高熵二进制，固定头段 + 加密 Speex 负载；内部实现走 `SoundUtility::Asiafly::SpeexFileIO` 和 `SndUtilImpl::PcmToSpx`。 | 已验证（封装存在）；具体加密算法未还原 |
| 能自己生成吗？ | **能调用 E听说自己的 DLL 生成**（不需要逆向算法）。`soundhelper` 原生插件导出 `sndConvertfile`/`sndConvertfileA`，CEF 侧可通过 `soundhelper/convertfile` 调用，参数名为 `srcFile` / `desFile`。 | 已验证（原生日志确认调用被正确解析执行） |
| 能独立用 ffmpeg/标准库生成吗？ | **不能**（现有证据下）。`D:\ETS\ffmpeg\ffmpeg.exe` 支持 Ogg Speex 封装但无法识别该 `.spx`（`Invalid data found when processing input`）。 | 已验证 |
| 能否直接用现成 API 把任意 mp3 转成评分可用的 spx？ | **未验证成功**：端点参数已找到，但通过 CDP 调用 `convertfile` 后返回 `{"errorCode":0,"flag":0}` 且目标文件未生成。原生日志显示调用进入 `OnConvertfile` 并打印 `convertfile, src -> des`，但无后续成功/失败日志、无输出文件。可能是该接口仅处理特定容器（wav/pcm）或需要额外初始化状态。 | 已验证（失败事实）+ 推断（原因） |

---

## 1. 字节级证据

### 1.1 魔数与文件头

对 179 个 `.mp3.spx` 全量扫描：

```
spx size % 10 == 0 : 179/179
spx starts OggS    : 0/179
Speex in first 64  : 0/179
```

代表样本 `D:\ETS\soundfiles\public_830e19da4b5b423fad9db263b6a095d7_1796389212181.mp3.spx`（14310 字节，用户点名的 14310 样本）：

```
offset 0x00: 3e 9d 23 9a 20 00 01 7f ff ff ff ff ff db 6d b6 db 6d b6
offset 0x10: 80 5c bf ff f0 3f 3b cf ed b6 da 7f ee 44 8c 4a 69 ff 36
offset 0x20: c7 6b 66 08 2c b6 1c f8 aa e7 fa 3e 60 4c 35 8e b6 49 12
```

对照样本 `public_1392c0e6444e4ee39d208e34f2a15143_1791189616690.mp3.spx`（13780 字节）：

```
offset 0x00: 3b 9d 6c e8 29 f9 87 c6 18 9e c9 d1 19 d6 0f d3 c9 08 7a 2a
```

对照标准 OggSpeex：`OggS 00 02 ... Speex   `；对照裸 Speex：`speex_header` 以 `Speex   ` (0x53706565...) 开头。都不匹配。

### 1.2 固定头段分组

前 16 字节直方图（`_line2_deep.py` 输出）：

```
3e 9d 23 9a 20 00 01 7f ff ff ff ff ff db 6d b6  x61  （占 61/179）
其余 118 个样本：每个独立随机头
```

对 61 个同头样本中的两个做前 96 字节逐字节比对：**96/96 完全相同**。说明头 96 字节不是随机的，是同一种编码配置下的固定常量（可能含初始化向量/配置字段）。

### 1.3 熵分析

`public_830e...spx`（14310 字节）分块熵：

```
0:    7.428     1000: 7.373     2000: 7.796
3000: 7.766     4000: 7.782     5000: 7.773
6000: 7.779     7000: 7.778     8000: 7.771
9000: 7.766     10000: 7.758    11000: 7.761
12000: 7.782    13000: 7.779    14000: 7.270
```

全文件熵 7.954（接近 8.0 的理论上限）。字节频率 min=28, max=176, 期望均匀值 55.9——接近均匀分布，符合加密/混淆后的密文特征，不符合未压缩 Speex 比特流（Speex 的帧头和低比特率编码会留下明显结构）。

### 1.4 排除简单变换

`_line2_crypto.py` 结果（最新一对 + 最早一对）：

```
XOR(mp3, spx) 熵: 7.999 / 7.981
XOR 周期检测最佳命中率: 0.44% / 0.42% （1,2,3,4,8,...,4096 周期全部无效）
spx == ~mp3        : False
spx == reverse(mp3): False
```

mp3 与 spx 长度比 1.09–1.76，且所有 spx 长度都是 10 的倍数（179/179），暗示按固定块大小封装/对齐。

### 1.5 ffmpeg 实测

```
D:\ETS\ffmpeg\ffmpeg.exe -hide_banner -i <spx>
=> Invalid data found when processing input

-f speex -i <spx>
=> Unknown input format: 'speex'   （该 ffmpeg 只有 speex muxer 无 demuxer）

-f ogg -i <spx>
=> End of file

-formats | Select-String 'speex|ogg'
=>  E spx  Ogg Speex   （只支持封装输出）
```

### 1.6 ISE 上传负载的旁证

`data/ise_frames3.json` 第 1 帧（音频帧）中 protobuf 字段包含：

```
... 4f 99 01 a3 d9 8c ed b9 ...  （大段高熵音频数据）
... 5a 15 0a 13 73 70 65 65 78 40 00 48 00 50 00   // "speex" 字符串 + 二进制字段
```

`5a 15 0a 13 "speex" 40 00 48 00 50 00` 是 protobuf 的 `extra` 字段，值为 `speex` 加多个参数。所有后续音频帧（224 字节）也都以 `KtQB...`/`KtQBO...` 开头（protobuf 内层），负载同样高熵，结尾带 `ce b5 07 4e 57 45 78 00 00`（解码后尾部含 `speex`）。这说明：

- 发给评分服务的确实是 Speex 编码帧，不是 mp3；
- 但本地 `.spx` 文件与上传帧之间的关系（逐帧封装/加密）未在本线还原。

---

## 2. 原生实现定位

### 2.1 soundhelper 插件（核心发现）

`D:\ETS\plugins\soundhelper\soundhelper.pln`，3,175,936 字节，PE32 DLL（MZ/PE 头，machine 0x014c）。

导出表（33 个函数，`_line2_pe.py` 解析 PE 导出目录 0x2dd540）：

```
EXP sndConvertfile     ord=8  rva=0x54120
EXP sndConvertfileA    ord=9  rva=0x54170
EXP sndRecord          ord=26 rva=0x54020
EXP sndGetParam        ord=16 rva=0x53dc0
...
```

这说明 E听说自带一个完整的音频编码 DLL，**不需要自己实现 Speex 编码器**。

### 2.2 内部字符串证据（Speex 封装实现）

`soundhelper.pln` 中的 ASCII 字符串（文件偏移）：

```
0x2AEC1F: "[SndUtilImpl::GetParam] keys: ... _speex_frame_size: ..."
          "[SndUtilImpl::SetFramesizeByQuality] quality: ..."
          "[SndUtilImpl::PcmToSpx] pcm to spx error! dest data size not enough"
0x2F1A70: ".?AVSpeexFileIO@SoundUtility@Asiafly@@"   （C++ RTTI 类名）
          ".?AVWovFileIO@SoundUtility@Asiafly@@"
          ".?AVMp3FileIO@SoundUtility@Asiafly@@"
0x2B8214: ".tmp  WYF  .spx  .wov"  （文件扩展名表）
0x2B0E32: "soundhelper::OnConvertfile get desfile fail"
0x2B0D74: "srcFile"
0x2B0DC0: "desFile"
0x2B02E4: "saveSpxFile"
0x2B0350: "spxQuality"
```

结论：`soundhelper.pln` 内含 `SpeexFileIO`、`Mp3FileIO` 两套文件 IO 类，以及 `PcmToSpx` 转换函数。`.spx` 是它自己的 `SpeexFileIO` 写出的私有格式（字符串里出现 `WYF` 和 `.wov`，`WYF` 可能是其加密/校验标记，未做进一步验证）。

### 2.3 其他二进制扫描

对 `D:\ETS` 下所有 `.dll/.exe/.ocx/.sys`（25 个）扫描 `speex/Speex/OggS`：

```
\7z.dll              speex @801276
\libcef.dll          speex @118178835, Speex @118178841, OggS @61775882
\ffmpeg\ffmpeg.exe   speex @41802384, Speex @42620947, libspeex @41802381, OggS @3617625
```

`libcef.dll`/`7z.dll` 的命中是附带字符串；`ffmpeg.exe` 有 libspeex 编码能力但只有 `spx` **muxer**（OggSpeex 封装），无法输出本私有 `.spx`。**真正能产出该格式的是 `soundhelper.pln`。**

---

## 3. JS 侧证据（参数与路径构造）

`PROJECT_ROOT\data\js\index.js`：

| 偏移 | 内容 | 说明 |
|---|---|---|
| 3370255 | `const h="10", g=r.isSpeexMode?"spx":void 0` | spxQuality 硬编码 `"10"` |
| 3379030 | `const T=v4().replace(/-/g,""), R="spx"==g?DefaultRecordFile.suffix:".wav", O=\`${a}public_${T}_${Date.now()}${R}\`` | 录音文件名构造（根目录 `${EXE_PATH}\soundfiles\`） |
| 3379510 | `const j={recordTime:D,filePath:O,dataStreamType:g}; "spx"==g&&(j.spxQuality=h,j.saveSpxFile=1)` | 录音参数：spx 模式带 quality + saveSpxFile |
| 3383492 | `evaluateAudioFile: ... m&&(i=await getAudioFormatFilePath(i,".spx"), a=i.includes(".spx"), a&&(t.spxQuality=h), t.isSpeex=a)` | 重评时优先找同名 `.spx` 文件 |
| 3456015 | `t.isSpeexMode&&(a=await getAudioFormatFilePath(a,".spx"), o.isSpeex=a.includes(".spx"), o.isSpeex&&(o.spxQuality=SPX_QUALITY))` | 本地评分入口同样优先 `.spx` |
| 2521323 | `getAudioFormatFilePath`: `r=\`${EXE_PATH}\\soundfiles\\${n}\``, `o=r+t`, `i=r+DefaultRecordFile.suffix+t`, 存在则返回 | `.spx` 必须放在 `D:\ETS\soundfiles\` 且文件名与 mp3 同名 |

`PROJECT_ROOT\data\js\sndhelper.js` 第 1 行：

```js
convert(e,a){ ... e.id=this.__uid; cef.message.sendMessage(s,"soundhelper","convertfile",JSON.stringify(e)) }
```

**重要**：`index.js` 全量扫描 `convertfile` 出现 0 次。也就是说，主业务流程**不调用** `convertfile`；`.spx` 是 `soundhelper/record` 在录音时同步生成的（`saveSpxFile:1`），`convertfile` 只是一个暴露给插件/调试用的独立接口。

---

## 4. convertfile 实测（本线新做）

### 4.1 测试环境

E听说正在运行（PID 3264 等 8 个 ETSShell），CDP `http://127.0.0.1:10086/json/list` 返回 1 个 page。

### 4.2 参数探测过程

1. 原始猜测参数（`filePath/targetPath/format` 等）→ 返回 `{"errorCode":0,"flag":0}`，原生日志报 `get id fail`（缺 `id`）。
2. 加 `id` 后 → 日志报 `get srcfile fail`（字段名错）。
3. 从 `soundhelper.pln` 字符串找到真实字段名 `srcFile` @0x2B0D74、`desFile` @0x2B0DC0。
4. 用 `{id, srcFile, desFile, format:'spx', spxQuality:'10'}` 调用 → 原生日志（`D:\ETS\logs\shell_2026-12-4.log` 20649–20654 行）：

```
[1204/210735:INFO:soundhelper.cpp(899)] action->convertfile, args->{"id":"...","srcFile":"D:\\ETS\\soundfiles\\public_830e...1389212181.mp3","desFile":"D:\\ETS\\soundfiles\\_line2_test_convert3.spx","format":"spx","spxQuality":"10"}
[1204/210735:INFO:soundhelper.cpp(847)] convertfile, D:\ETS\soundfiles\public_830e...1389212181.mp3 -> D:\ETS\soundfiles\_line2_test_convert3.spx
```

**调用被正确解析并执行**（`soundhelper.cpp:847` 是成功进入转换流程的日志点）。但返回值仍是 `{"errorCode":0,"flag":0}`，且 `D:\ETS\soundfiles\_line2_test_convert3.spx` **未生成**。

### 4.3 对照：另一条线用 `soundhelper/record` 成功生成

`D:\ETS\soundfiles\line1_test2.mp3.spx`（1060 字节）与真实录音样本头 64 字节**完全一致**：

```
line1_test2.mp3.spx  head64: 3e 9d 23 9a 20 00 01 7f ff ff ff ff ff db 6d b6 db 6d b6 ...
真实录音 spx         head64: 3e 9d 23 9a 20 00 01 7f ff ff ff ff ff db 6d b6 db 6d b6 ...
```

这说明 **`.spx` 的正确生成路径是 `soundhelper/record`（带 `saveSpxFile:1, spxQuality:"10", dataStreamType:"spx"`），不是 `convertfile`**。录制过程中 E听说同时写出 mp3 与 spx。

### 4.4 对"快速清理"目标的直接影响

已确认事实（用户给的）：原文音频直接提交返回 `is_rejected=true total_score=0 reject_type=128`。本线分析表明：

- ISE 评分通道期望 Speex 编码帧（protobuf `speex` 字段），mp3 原文被拒；
- 本地必须有 `.spx` 同名文件，重评入口才会设置 `isSpeex=true, spxQuality="10"`；
- `.spx` 不是标准格式，外部工具（ffmpeg）造不出来；
- 可用的路径是：用 E听说自己的 `soundhelper/record` 播放/重录目标音频，让它同步产出 spx；或继续逆向 `soundhelper.pln` 的 `PcmToSpx` 导出函数直接调用（DLL 导出表里有 `sndConvertfile`/`sndConvertfileA`，但经 `convertfile` 端点调用未产出文件，需进一步查 `OnConvertfile` 的失败分支）。

---

## 5. 无法确认的部分（明确标注）

| 项目 | 状态 |
|---|---|
| `.spx` 的完整二进制布局（头各字段含义、块长度、校验/IV） | **未还原**。只知道头 96 字节在同配置下固定，负载高熵，长度对齐 10 字节。 |
| 加密算法（是否 AES/异或流/自定义编码） | **未定位**。插件中未找到 `AES`/`encrypt` 字符串，但也未做反汇编确认。 |
| `convertfile` 为何不产出文件 | **推断**：该接口可能只接受特定源格式（如 wav/pcm）或需要先通过 `init` 建立实例上下文。原生日志到 `soundhelper.cpp:847` 后无更多输出，无法从日志区分。 |
| `sndConvertfile`/`sndConvertfileA` 的直接调用签名 | **未找到文档/符号**。导出表只有函数名和 RVA，无参数签名。 |

---

## 6. 产出文件清单（本线只读分析 + 少量测试脚本）

| 文件 | 说明 |
|---|---|
| `PROJECT_ROOT\data\report_line2.md` | 本报告 |
| `PROJECT_ROOT\_line2_analyze_spx.py` | 179 对样本字节级分析（头/熵/魔数/长度） |
| `PROJECT_ROOT\_line2_deep.py` | 头分组、熵分布、二进制字符串扫描 |
| `PROJECT_ROOT\_line2_crypto.py` | XOR/周期/取反/reverse 排除测试 |
| `PROJECT_ROOT\_line2_pe.py` | soundhelper.pln PE 导出表 + 字符串上下文 |
| `PROJECT_ROOT\_line2_try_convert3.py` | CDP 触发 convertfile 实测 |

所有脚本为只读分析或测试性调用，未修改 `D:\ETS` 下任何原有文件，未创建 git commit。
