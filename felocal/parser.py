# -*- coding: utf-8 -*-
"""
content.json 解析器 —— 把各题型的原始 JSON 转成统一的 Question 列表。

题型来自官方真实样本（ets读取/北京初中resoure、广东初中resoure）与
Fuck_ets100 的 ETS100AnswerReader.kt 常量表：

  collector.role          听选信息 / 回答问题 / 提问     info.question[].std[].value
  collector.3q5a          广东高中 3问5答               info.question[].std[]（多个参考答案）
  collector.choose        听后选择                      info.xtlist[].answer + xxlist[]
  collector.picture       信息转述 / 听后转述           info.std[].value（多档范文）
  collector.fill          听后记录 / 填空               info.std[].value（题号 xth）
  collector.dialogue      回答问题                      info.question[].std[].value
  collector.read          模仿朗读 / 短文朗读            info.value（无答案）
  collector.repeat_essay  短文复述 / 逐句跟读
  word.*                  词汇类（choice/write/read/dictation/translate_*）
"""
from __future__ import annotations

import html
import re
import difflib
from dataclasses import dataclass, field
from typing import Any


# ─────────────────────────── 数据模型 ───────────────────────────
@dataclass
class Option:
    label: str
    text: str


@dataclass
class Question:
    """一道题"""
    no: str = ""
    stem: str = ""
    options: list[Option] = field(default_factory=list)
    answers: list[str] = field(default_factory=list)
    kind: str = "text"          # text | choice | fill | essay | read
    note: str = ""
    audio: str = ""             # 相对 material/ 的音频文件名
    image: str = ""             # 相对 material/ 的图片文件名

    def correct_label(self) -> str:
        return self.answers[0] if self.answers else ""


@dataclass
class Section:
    """一个题型包"""
    group: str
    structure_type: str
    questions: list[Question] = field(default_factory=list)
    passage: str = ""           # 听力原文 / 朗读原文
    topic: str = ""
    error: str = ""
    audio: str = ""             # 整节共用的音频（如 choose 的 content.mp3）
    image: str = ""             # 整节配图
    tag: str = ""               # 缓存目录名，前端用它拼 /media/ 链接
    real_id: str = ""           # 官方题目实体 ID（抓包 entity_id 对应）
    code_id: str = ""           # 官方挂载键 st1/st2...

    @property
    def type_label(self) -> str:
        return TYPE_LABELS.get(self.structure_type, self.structure_type or self.group)


TYPE_LABELS = {
    "collector.role": "听选信息 / 回答问题",
    "collector.3q5a": "3问5答",
    "collector.choose": "听后选择",
    "collector.picture": "信息转述",
    "collector.fill": "听后记录 / 填空",
    "collector.dialogue": "交际应答",
    # collector.read 在 E听说 客户端里显示为「朗读句子」：
    # 一个包 = 若干句，逐句朗读，没有标准答案
    "collector.read": "朗读句子",
    "collector.word": "短文朗读",
    "collector.repeat_essay": "短文复述",
    "word.choice": "词汇选择",
    "word.write": "单词拼写",
    "word.read": "单词跟读",
    "word.dictation": "词汇听写",
    "word.translate_en_cn": "英译中",
    "word.translate_cn_en": "中译英",
}


# ─────────────────────────── 文本清洗 ───────────────────────────
_TAG_RE = re.compile(r"<[^>]+>")
_TH_RE = re.compile(r"ets_th\d+\s*")
_SM_RE = re.compile(r"ets_sm\d+\s*")


def clean(text: Any) -> str:
    """
    清洗官方文本：
      * 去 ets_th{数字} / ets_sm{数字} 前缀（题号/题目标记）
      * </br> / <br> / <br/> 统一成换行（官方大量使用闭合写法 </br>）
      * </p><p> → 换行，其余 HTML 标签删掉
      * 去零宽空格，反转义 HTML 实体
    """
    if text is None:
        return ""
    s = str(text)
    # 先处理官方特有的 </br>（不符合 HTML 规范但满天飞）
    s = re.sub(r"</br\s*>", "\n", s, flags=re.I)
    s = s.replace("</p><p>", "\n").replace("</p>", "\n").replace("<p>", "")
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = _TAG_RE.sub("", s)
    s = s.replace("\u200b", "").replace("\ufeff", "")
    s = html.unescape(s)
    s = _TH_RE.sub("", s)
    s = _SM_RE.sub("", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"[ \t]*\n[ \t]*", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _vals(items: Any) -> list[str]:
    """
    从 [{'value': ...}] 里取非空 value（去重保序）。
    官方 role 题型会给 20+ 条「都可接受」的口语答案，短的更容易说，
    调用方可自行排序；这里只负责去重保序。
    """
    out: list[str] = []
    if not isinstance(items, list):
        return out
    for it in items:
        if isinstance(it, dict):
            v = clean(it.get("value") or it.get("ai") or "")
        else:
            v = clean(it)
        if v and v not in out:
            out.append(v)
    return out


def sort_by_length(answers: list[str]) -> list[str]:
    """答案按长度升序：越短越容易一次说对"""
    return sorted(answers, key=lambda a: (len(a.split()), len(a)))


def _norm_key(s: str) -> str:
    """粗归一化：只留字母数字小写"""
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _similar(a: str, b: str) -> float:
    """两条文本的相似度 0~1（difflib 快速版，够用）"""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.real_quick_ratio() < 0.75:
        return sm.real_quick_ratio()
    if sm.quick_ratio() < 0.75:
        return sm.quick_ratio()
    return sm.ratio()


def pick_diverse(answers: list[str], limit: int = 6, threshold: float = 0.72) -> list[str]:
    """
    从一堆参考范文中挑出真正不同的几条。

    官方的 collector.dialogue 动辄给 20~120 条可接受答案，
    collector.picture 给 11~17 篇只差一两个词的范文 —— 全列出来反而没法用。
    这里先按长度排序（短的容易说），再用相似度阈值去重。
    """
    ordered = sort_by_length(answers)
    picked: list[str] = []
    picked_keys: list[str] = []

    for a in ordered:
        k = _norm_key(a)
        if not k:
            continue
        if any(_similar(k, pk) >= threshold for pk in picked_keys):
            continue
        picked.append(a)
        picked_keys.append(k)
        if len(picked) >= limit:
            break

    return picked or ordered[:limit]


def _opt_list(items: Any) -> list[Option]:
    """xtlist 里的 xxlist / options"""
    out: list[Option] = []
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        label = str(it.get("xx_mc") or it.get("label") or "").strip()
        text = clean(it.get("xx_nr") or it.get("text") or "")
        if label or text:
            out.append(Option(label=label, text=text))
    return out


# ─────────────────────────── 各题型解析 ───────────────────────────
def parse_content_json(cj: dict, group: str = "") -> Section:
    """主入口：解析一个 content.json"""
    if isinstance(cj, list):
        cj = cj[0] if cj else {}
    if not isinstance(cj, dict):
        return Section(group=group, structure_type="", error="content.json 不是对象")

    st = str(cj.get("structure_type") or "").strip()
    info = cj.get("info") or {}
    sec = Section(group=group or st or "未命名题型", structure_type=st)

    if not isinstance(info, dict):
        sec.error = "info 字段缺失"
        return sec

    sec.passage = clean(info.get("st_nr") or info.get("value") or "")
    sec.topic = clean(info.get("topic") or "")
    # 整节共用媒体：听力/朗读题的 content.mp3，转述题的 content.jpg
    sec.audio = str(info.get("audio") or "").strip()
    sec.image = str(info.get("image") or "").strip()

    try:
        if st in ("collector.role", "collector.dialogue", "collector.3q5a"):
            _parse_question_list(info, sec)
        elif st == "collector.choose" or st == "word.choice":
            _parse_choose(info, sec)
        elif st == "collector.fill" or st == "word.dictation" or st == "word.write":
            _parse_fill(info, sec)
        elif st == "collector.picture" or st == "collector.repeat_essay":
            _parse_picture(info, sec)
        elif st == "collector.read" or st == "word.read":
            _parse_read(info, sec)
        elif st == "collector.word":
            _parse_word_passage(info, sec)
        elif st.startswith("word.translate"):
            _parse_translate(info, sec)
        else:
            # 未知题型：把能捞的都捞出来
            _parse_unknown(info, sec)
    except Exception as e:                       # 单题失败不影响整卷
        sec.error = f"解析异常: {e}"

    return sec


def _parse_question_list(info: dict, sec: Section) -> None:
    """
    collector.role / dialogue / 3q5a：info.question[] 每项有 std[]

    官方对同一道口语题会给 20~120 条都可接受的答案（口音、句式、长短各异），
    全列出来没法看。这里按长度排序 + 相似去重，只留最有代表性的几条。
    """
    qs = info.get("question")
    if not isinstance(qs, list):
        return
    for idx, q in enumerate(qs, 1):
        if not isinstance(q, dict):
            continue
        no = str(q.get("xh") or q.get("xth") or idx)
        stem = clean(q.get("ask") or "")
        if not stem:
            stem = clean(q.get("value") or "")

        raw = _vals(q.get("std"))
        if not raw:
            single = clean(q.get("answer") or "")
            if single:
                raw = [single]

        total = len(raw)
        answers = pick_diverse(raw, limit=6)

        note = ""
        if q.get("askaudio"):
            note = f"提问音频: {q['askaudio']}"
        if total > len(answers):
            note = (note + " · " if note else "") + f"共 {total} 条参考答案，已去重"

        sec.questions.append(Question(
            no=no, stem=stem, answers=answers,
            kind="text", note=note,
            audio=str(q.get("askaudio") or q.get("sucai") or "").strip(),
        ))


def _parse_choose(info: dict, sec: Section) -> None:
    """
    collector.choose：info.xtlist[] 每项一道小题。

    实测字段（real_id=897052）：
        xt_xh     小题号
        xt_nr     占位符（'ets_th1'），不是题干
        xt_value  真正的题干文本  ← 关键
        answer    正确答案（'D'）
        xt_wj     小题音频（'content_1.mp3'）
        xt_analy  解析
        xxlist    选项列表
    """
    xs = info.get("xtlist")
    if not isinstance(xs, list):
        return

    # 整包共用的听力材料（听录音选答案时，小题本身可能没有文字题干）
    shared = clean(info.get("st_nr") or info.get("st_sm") or "").strip()

    for idx, q in enumerate(xs, 1):
        if not isinstance(q, dict):
            continue
        no = str(q.get("xt_xh") or idx)

        # 题干优先级：xt_value 才是正文，xt_nr 多为占位符
        stem = clean(q.get("xt_value") or "").strip()
        if not stem:
            cand = clean(q.get("xt_nr") or "").strip()
            # 排除 ets_th1 这类占位符
            if cand and not re.fullmatch(r"ets_[a-z]*\d+", cand, re.I):
                stem = cand

        # 小题没题干 → 用整段听力材料作提示（注明是共享材料）
        note = clean(q.get("xt_analy") or "").strip()
        if not stem and shared:
            note = (note + "\n\n" if note else "") + "【听力材料】\n" + shared

        opts = _opt_list(q.get("xxlist"))
        ans = str(q.get("answer") or "").strip().upper()

        sec.questions.append(Question(
            no=no, stem=stem, options=opts,
            answers=[ans] if ans else [], kind="choice",
            note=note,
            audio=str(q.get("xt_wj") or ""),
            image=str(q.get("xt_pic") or ""),
        ))


def _parse_fill(info: dict, sec: Section) -> None:
    """
    collector.fill：听后记录 / 填空。

    实测结构（real_id=897059）：
        info.value    整段听力原文
        info.analyze  带空格的题干（<p>... ________ ...</p>）
        info.std[]    答案列表，每项 {xth: 小题号, value: 答案}

    题干按行拆开后，与 std 的小题号对齐。
    """
    std = info.get("std")
    if not isinstance(std, list):
        return

    # 题干行：从 analyze 拆出每一条含空的句子
    stems: list[str] = []
    for src in (info.get("analyze"), info.get("value")):
        txt = clean(src or "")
        if not txt:
            continue
        for line in txt.split("\n"):
            line = line.strip()
            if not line:
                continue
            if "_" in line or stems == []:
                stems.append(line)
        if stems:
            break

    for idx, it in enumerate(std, 1):
        if not isinstance(it, dict):
            continue
        no = str(it.get("xth") or it.get("xh") or idx)
        v = clean(it.get("value") or "")

        # 题干按序号取；取不到就用整段
        stem = ""
        try:
            ni = int(no) - 1
            if 0 <= ni < len(stems):
                stem = stems[ni]
        except ValueError:
            pass
        if not stem and stems:
            stem = stems[min(idx - 1, len(stems) - 1)]

        # 去掉行内的题号前缀（"16. xxx" → "xxx"）
        stem = re.sub(r"^\s*\d+\s*[.、)．]\s*", "", stem).strip()

        sec.questions.append(Question(
            no=no, stem=stem, answers=[v] if v else [], kind="fill",
            note=clean(it.get("ai") or ""),
            audio=str(it.get("audio") or ""),
        ))


def _parse_picture(info: dict, sec: Section) -> None:
    """
    collector.picture：信息转述 / 看图说话。

    注意：这是「一道题」，不是多道小题。
        info.topic     题目主题（真正要说的内容）
        info.keypoint  关键句提示
        info.std[]     多个档次的参考范文（同一道题的不同写法）
        info.image     题图

    所以整包只产出一道题，范文作为这道题的多个参考答案并列。
    """
    topic = clean(info.get("topic") or "").strip()
    kp = clean(info.get("keypoint") or "").strip()
    raw = _vals(info.get("std"))

    # 题干：主题优先，没主题就用第一句关键句
    stem = topic
    if not stem and kp:
        first = kp.split("\n")[0] if "\\n" not in kp else kp.split("\n")[0]
        stem = first[:120]

    answers = []
    if raw:
        # 挑几条真正不同的范文（同题不同档次的写法）
        answers = pick_diverse(raw, limit=3)

    q = Question(
        no="1",
        stem=stem or "信息转述（看图/看提示说话）",
        answers=answers,
        kind="essay",
        note=kp,
        image=str(info.get("image") or ""),
        audio=str(info.get("audio") or ""),
    )
    sec.questions.append(q)


def _parse_read(info: dict, sec: Section) -> None:
    """
    collector.read —— 朗读句子。

    E听说 里显示为「朗读句子（N 小题，共 X 分）」，一个包就是一组句子。

    实测结构（real_id=1010522）：
        info.value    第一句（只有一句）
        info.analyze  全部句子，用 </br> 分隔，带 "1. " "2. " 编号
        info.translate 中英对照

    所以句子要从 analyze 拆，value 只是第一条。
    """
    val = clean(info.get("value") or "").strip()
    ana = clean(info.get("analyze") or "").strip()
    trans = clean(info.get("translate") or "").strip()

    # 句子列表：analyze 里是全集，value 是补充
    lines: list[str] = []
    src = ana or val
    for raw in str(src).split("\n"):
        line = raw.strip()
        if not line:
            continue
        # 去掉 "1. " 这类编号
        line = re.sub(r"^\s*\d+\s*[.、)．]\s*", "", line).strip()
        if line and line not in lines:
            lines.append(line)

    if val and val not in lines:
        lines.insert(0, val)

    if lines:
        sec.passage = "\n".join(lines)

    sec.questions.append(Question(
        no="1",
        stem=f"朗读句子（共 {len(lines)} 句，逐句朗读，无标准答案）"
             if lines else "朗读句子（本题无标准答案，按原文发音朗读）",
        answers=lines,
        kind="read",
        note=("【中英对照】\n" + trans) if trans and trans != src else "",
        audio=str(info.get("audio") or ""),
        image=str(info.get("image") or ""),
    ))


def _parse_word_passage(info: dict, sec: Section) -> None:
    """
    collector.word —— 短文朗读。

    同样是一道题：
        info.value      英文原文
        info.translate  中英对照
        info.read_title 标题
    """
    body = clean(info.get("value") or "").strip()
    trans = clean(info.get("translate") or "").strip()
    title = clean(info.get("read_title") or "").strip()

    if body:
        sec.passage = body

    stem = "短文朗读（本题无标准答案，按原文发音朗读）"
    if title:
        stem = f"短文朗读：{title}"

    note_parts = []
    if trans and trans != body:
        note_parts.append("【中英对照】\n" + trans)

    sec.questions.append(Question(
        no=str(info.get("xh") or "1"),
        stem=stem,
        answers=[body] if body else [],
        kind="read",
        note="\n\n".join(note_parts),
        audio=str(info.get("audio") or ""),
        image=str(info.get("image") or ""),
    ))


def _parse_translate(info: dict, sec: Section) -> None:
    answers = _vals(info.get("std"))
    if not answers:
        v = clean(info.get("value") or "")
        if v:
            answers = [v]
    sec.questions.append(Question(
        no="", stem=clean(info.get("question") or info.get("topic") or "翻译"),
        answers=answers, kind="text",
    ))


def _parse_unknown(info: dict, sec: Section) -> None:
    """兜底：把 question / xtlist / std 里能找到的答案都捞出来"""
    for key, kind in (("question", "text"), ("xtlist", "choice"), ("std", "fill")):
        v = info.get(key)
        if not isinstance(v, list):
            continue
        for i, it in enumerate(v, 1):
            if not isinstance(it, dict):
                continue
            if key == "xtlist":
                ans = str(it.get("answer") or "")
                sec.questions.append(Question(
                    no=str(it.get("xt_xh") or i), stem=clean(it.get("xt_nr") or ""),
                    options=_opt_list(it.get("xxlist")),
                    answers=[ans] if ans else [], kind="choice"))
            else:
                sec.questions.append(Question(
                    no=str(it.get("xh") or it.get("xth") or i),
                    stem=clean(it.get("ask") or ""),
                    answers=_vals(it.get("std")) or ([clean(it.get("value"))] if it.get("value") else []),
                    kind=kind))
