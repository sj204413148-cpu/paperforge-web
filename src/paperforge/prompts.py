"""Five-stage prompt builders shared by Mode A (built-in agents) and Mode B (external agents).

Every builder is a pure function of project state. No discipline-specific wording is hardcoded;
all domain constraints come from the project's own ResearchPlan (glossary / invariants).
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import docprofiles, templates
from .config import DEGREE_PROFILES
from .docs_io import scrub_pii, summarize_material
from .scholar import format_gbt7714

SYSTEM_BASE = (
    "你是一个多智能体学术写作流水线中的专职智能体。"
    "你严谨、克制、重视证据：只使用给定的真实文献编号，绝不编造文献、数据、实验结果、访谈原话或统计数字；"
    "需要具体数值但材料未提供时，使用定性表述或写明“（待补充实测数据）”。"
)

ROLES: dict[str, dict[str, str]] = {
    "plan": {"role": "选题与大纲规划师", "emoji": "🧭",
             "duty": "判定学科范式，提炼研究缺口、创新点、技术路线，建立术语表与全文约束，产出章节树"},
    "literature": {"role": "文献情报员", "emoji": "📚",
                   "duty": "按章节主题生成中英文检索式，真实检索入库并筛选排序"},
    "write": {"role": "章节撰稿人", "emoji": "✍️",
              "duty": "按任务包分片并行写作，每个分片独立上下文，仅引用给定文献编号"},
    "review": {"role": "审稿人", "emoji": "🔍",
               "duty": "结合机器质检结果，审查逻辑、论证、术语与口径一致性，输出可执行修改意见"},
    "edit": {"role": "统合编辑", "emoji": "🧩",
             "duty": "按审稿意见定点返修、统一术语、规整引用编号、生成中英文摘要"},
}


def role_info(stage: str) -> dict[str, str]:
    return ROLES.get(stage, {"role": stage, "emoji": "◆", "duty": ""})


def system_prompt(stage: str) -> str:
    info = role_info(stage)
    return f"{SYSTEM_BASE}\n你当前的角色是「{info['role']}」，职责：{info['duty']}。"


# ------------------------------------------------------------------ Shared context blocks
def _school_style_note(project: dict[str, Any]) -> str:
    owner = str(project.get("user_id") or "local")
    tpl = templates.get_template(project.get("school_template"), user_id=owner)
    if tpl.get("school_name") != "贵州师范大学":
        return ""
    notes = [
        "本稿采用贵州师范大学本科毕业论文（设计）官方模板（校发〔2019〕69号）：",
        "参考文献原则上不少于 10 篇正式学术文献，并兼顾外文文献；",
    ]
    hstyle = tpl.get("heading_style")
    if hstyle == "numeric":
        notes.append("标题编号采用理工农类规范：一级“1.”、二级“1.1.”、三级“1.1.1.”；")
    elif hstyle == "cn_arts":
        notes.append("标题编号采用人文社科/艺体类规范：一级“一、”、二级“（一）”、三级“1.”、四级“（1）”；")
    if project.get("doc_type") == "毕业初稿":
        notes.append("中文摘要须严格控制在 300 字以内。")
    return "".join(notes)


def project_context(project: dict[str, Any], material_budget: int = 2500) -> str:
    degree = project.get("degree") or "本科"
    prof = DEGREE_PROFILES.get(degree, DEGREE_PROFILES["本科"])
    material = scrub_pii(summarize_material(project.get("material") or "", material_budget))
    extra = docprofiles.format_doc_fields(project, for_llm=True)
    hint = docprofiles.writing_hint(project.get("doc_type"))
    school_note = _school_style_note(project)
    lines = [
        f"【题目】{project.get('title', '')}",
        f"【文种】{project.get('doc_type', '毕业初稿')}",
        f"【学历层次】{degree}（写作深度：{prof['depth']}）",
        f"【写作语言】{project.get('language', '中文')}",
        f"【全文目标字数】约 {project.get('words', 10000)} 字",
    ]
    if extra:
        lines.append(f"【文种专属信息】\n{extra}")
    if hint:
        lines.append(f"【文种体例要求】{hint}")
    if school_note:
        lines.append(f"【学校模板规范】{school_note}")
    lines.append(f"【用户提供的素材与思路】\n{material or '（未提供，请依据题目合理界定研究情境）'}")
    return "\n".join(lines)


def plan_of(project: dict[str, Any]) -> dict[str, Any]:
    meta = project.get("meta") or {}
    plan = meta.get("plan")
    return plan if isinstance(plan, dict) else {}


def plan_summary(plan: dict[str, Any]) -> str:
    if not plan:
        return "（尚无研究规划）"
    parts = [
        f"【学科与范式】{plan.get('discipline', '')} / {plan.get('paradigm', '')}",
        f"【研究缺口】{plan.get('gap', '') or '（未给出）'}",
    ]
    inn = plan.get("innovations") or []
    if inn:
        parts.append("【创新点】\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(inn, 1)))
    route = plan.get("technical_route") or []
    if route:
        parts.append("【研究/技术路线】" + " → ".join(str(x) for x in route))
    inv = plan.get("invariants") or []
    if inv:
        parts.append("【全文必须一致遵守的约束】\n" + "\n".join(f"- {x}" for x in inv))
    gl = plan.get("glossary") or []
    if gl:
        rows = []
        for g in gl:
            if not isinstance(g, dict) or not g.get("canonical"):
                continue
            variants = "、".join(g.get("variants") or [])
            row = f"- {g['canonical']}"
            if variants:
                row += f"（不要写成：{variants}）"
            if g.get("definition"):
                row += f"：{g['definition']}"
            rows.append(row)
        if rows:
            parts.append("【术语表（必须使用规范写法）】\n" + "\n".join(rows))
    return "\n".join(parts)


def outline_text(sections: list[dict[str, Any]], mark_ids: set[str] | None = None) -> str:
    rows = []
    for s in sections:
        indent = "  " * (int(s.get("level") or 1) - 1)
        mark = " ◀ 你负责" if mark_ids and s.get("id") in mark_ids else ""
        intent = f"｜意图：{s['intent']}" if s.get("intent") else ""
        rows.append(f"{indent}{s['heading']}（约 {s.get('target_words', 0)} 字{intent}）{mark}")
    return "\n".join(rows) or "（暂无大纲）"


def compact_ref_line(ref: dict[str, Any], no: int, with_abstract: bool = False) -> str:
    line = format_gbt7714(ref, no)
    if with_abstract and ref.get("abstract"):
        line += f"\n    要点：{str(ref['abstract'])[:160]}"
    return line


# ------------------------------------------------------------------ Stage 1: Plan
PLAN_SCHEMA = {
    "discipline": "学科名称",
    "paradigm": "engineering | empirical | theoretical | review",
    "gap": "2-3 句，具体说明已有研究做到哪一步、还缺什么",
    "innovations": ["做了什么 + 解决了什么问题"],
    "technical_route": ["步骤1", "步骤2"],
    "glossary": [{"canonical": "规范术语", "variants": ["易混写法"], "definition": "一句话口径"}],
    "invariants": ["全文必须保持一致的研究对象/样本口径/架构边界/核心假设等"],
    "chapters": [{"level": 1, "heading": "一、绪论", "words": 300, "intent": "本节要交代或论证什么"}],
}


def build_plan_prompt(project: dict[str, Any], refs: list[dict[str, Any]]) -> dict[str, Any]:
    target = int(project.get("words") or 10000)
    skeleton = docprofiles.default_outline(project.get("doc_type"), target)
    skeleton_txt = "\n".join(
        ("  " * (n["level"] - 1)) + f"{n['heading']}（约 {n['words']} 字）" for n in skeleton
    )
    ref_txt = "\n".join(compact_ref_line(r, i) for i, r in enumerate(refs[:15], 1)) or "（暂无）"
    prompt = f"""你是流水线第一阶段——{role_info('plan')['role']}。动笔之前，先把这篇文稿想清楚。

{project_context(project)}

【用户已选的部分真实文献（供判断研究现状，可为空）】
{ref_txt}

【该文种的默认结构骨架（仅供参考，应按题目与范式细化或调整）】
{skeleton_txt}

【你的任务】按顺序完成：
1. 判定 discipline（学科）与 paradigm：engineering（系统/算法/设计研发）、empirical（以数据检验变量关系）、
   theoretical（概念/规范/理论思辨，如法学、哲学、文史）、review（综述梳理）。
2. gap：2-3 句，具体指出已有研究做到了哪一步、还差什么；要用到素材中的具体信息，禁止“研究尚不深入”之类空话。
3. innovations：3-5 条，每条“做了什么 + 解决了什么问题”，避免“首次提出”等夸大表述。
4. technical_route：4-6 步，从输入到结论的研究链条，每步能对应到后面的章节。
5. glossary：列出本文 5-12 个核心术语的规范写法；variants 填写写作中容易出现的混写/别称（如中英混写、简称、大小写变体），
   definition 用一句话界定口径。
6. invariants：3-6 条全文各章节必须一致遵守的事实与口径约束（研究对象与边界、样本/数据口径、核心方法设定、关键结论方向等）。
7. chapters：章节树。level 为 1 或 2（必要时 3）；一级章若含子节，其 words 仅覆盖章首导语（150-350 字）；
   所有 words 之和约等于 {target}；每节给出 intent；结构必须符合第 1 步判定的范式与文种体例。

【输出】严格输出一个 JSON 对象（不要 Markdown 代码块、不要解释），结构如下：
{json.dumps(PLAN_SCHEMA, ensure_ascii=False, indent=1)}
"""
    return {
        "stage": "plan",
        **role_info("plan"),
        "system": system_prompt("plan"),
        "prompt": prompt,
        "output_schema": PLAN_SCHEMA,
        "response_format": "json",
    }


# ------------------------------------------------------------------ Stage 2: Literature
LITERATURE_SCHEMA = {
    "queries": ["中文检索式", "english query"],
    "keep_criteria": "保留标准",
    "drop_criteria": "剔除标准",
}


def build_literature_prompt(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    selected_count: int,
) -> dict[str, Any]:
    plan = plan_of(project)
    topics = [s for s in sections if int(s.get("level") or 1) >= 2] or sections
    topic_txt = "\n".join(
        f"{i}. {s['heading']}" + (f"｜{s['intent']}" if s.get("intent") else "")
        for i, s in enumerate(topics, 1)
    ) or "（暂无大纲，请依据题目生成）"
    prompt = f"""你是流水线第二阶段——{role_info('literature')['role']}。

【题目】{project.get('title', '')}
{plan_summary(plan)}

【需要文献支撑的章节主题】
{topic_txt}

【当前已选文献数】{selected_count} 篇

【你的任务】
1. 生成 5-8 条中文检索式：具体到核心概念、方法或对象，不要“研究进展”“现状”这类泛词；同一主题的不同表述应分开。
2. 生成 3-5 条英文检索式：使用该领域通行的英文术语。
3. 给出文献保留标准与剔除标准（各 1-2 句）。

检索由系统调用 OpenAlex / Crossref / Semantic Scholar 真实执行，你只需给出检索式，不要列出任何具体文献。

【输出】严格输出一个 JSON 对象（不要 Markdown 代码块）：
{json.dumps(LITERATURE_SCHEMA, ensure_ascii=False, indent=1)}
"""
    return {
        "stage": "literature",
        **role_info("literature"),
        "system": system_prompt("literature"),
        "prompt": prompt,
        "output_schema": LITERATURE_SCHEMA,
        "response_format": "json",
    }


# ------------------------------------------------------------------ Stage 3: Write (per task)
def build_write_task_prompt(
    project: dict[str, Any],
    all_sections: list[dict[str, Any]],
    task_sections: list[dict[str, Any]],
    refs: list[dict[str, Any]],
    recommended: list[int],
    ref_limit: int = 40,
) -> str:
    plan = plan_of(project)
    ids = {s["id"] for s in task_sections}
    rec_set = set(recommended)
    # Include top refs PLUS all recommended refs (even those ranked past index 40) with their real 1-based index
    selected_indices: list[int] = list(range(1, min(len(refs), ref_limit) + 1))
    for rno in recommended:
        if 1 <= rno <= len(refs) and rno not in selected_indices:
            selected_indices.append(rno)
    selected_indices.sort()
    if selected_indices:
        ref_txt = "\n".join(
            compact_ref_line(refs[i - 1], i, with_abstract=(i in rec_set)) for i in selected_indices
        )
        rec_txt = "、".join(f"[{n}]" for n in recommended) if recommended else "（自行判断）"
        cite_rule = (
            f"引用用方括号编号，如 [3] 或 [2,5]，编号只能取已列出的真实文献编号（1-{len(refs)}）；"
            f"优先使用与本部分最相关的文献：{rec_txt}；引用须与文献内容相符，不得张冠李戴。"
        )
    else:
        ref_txt = "（暂无已选文献）"
        cite_rule = "当前没有可用文献，正文中不要出现任何 [n] 引用角标。"

    duties = []
    for s in task_sections:
        kind = "小节"
        idx = next((i for i, x in enumerate(all_sections) if x.get("id") == s.get("id")), -1)
        if int(s.get("level") or 1) == 1 and idx >= 0:
            children = []
            for nxt in all_sections[idx + 1:]:
                if int(nxt.get("level") or 1) <= 1:
                    break
                children.append(nxt["heading"])
            if children:
                kind = f"章首导语（下辖：{'、'.join(children)}；只写总起与过渡，不展开子节内容）"
            else:
                kind = "完整一章"
        intent = f"；意图：{s['intent']}" if s.get("intent") else ""
        duties.append(f"- {s['heading']}：约 {s.get('target_words', 600)} 字，{kind}{intent}")

    return f"""你是流水线第三阶段——{role_info('write')['role']}，与其他撰稿人并行写作，你只负责下列章节。

{project_context(project, material_budget=1800)}

{plan_summary(plan)}

【全文大纲（◀ 为你负责的部分，其余章节由其他撰稿人完成，不要越界重复其内容）】
{outline_text(all_sections, ids)}

【你负责的章节与篇幅】
{chr(10).join(duties)}

【可引用的真实文献（编号即角标）】
{ref_txt}

【写作要求】
1. 学术书面语，论证有依据，段落之间有逻辑推进；每节 2-5 个自然段，段间空一行；篇幅控制在目标字数 ±15%。
2. {cite_rule}
3. 严格使用术语表中的规范写法，遵守全文一致性约束；不得与约束矛盾。
4. 不编造数据、实验结果、问卷结果或引语；需要具体数值而材料未给出时写“（待补充实测数据）”。
5. 避免“随着……的发展”“综上所述”“值得注意的是”“首先/其次/最后”等模板套话；长短句交替。
6. 不使用列表符号、加粗或表格以外的 Markdown；确需表格时使用标准 Markdown 表格。

【输出格式】逐节输出，每节以「### 章节标题」开头（标题与上面列出的标题一字不差），其后直接是正文。
不要开场白，不要结尾总结，不要输出未分配给你的章节。
"""


# ------------------------------------------------------------------ Stage 4: Review
REVIEW_SCHEMA = {
    "verdict": "pass | revise",
    "summary": "一句话总评",
    "issues": [{
        "type": "逻辑 | 论证 | 术语 | 一致性 | 引用 | 重复 | 字数 | 表达",
        "section": "章节标题（与大纲一致）",
        "detail": "问题描述",
        "fix": "具体可执行的修改建议",
        "severity": "error | warning | info",
    }],
}


_EVIDENCE_SENT_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*%|\b(?:p\s*[<≤=]|F1|ACC|AUC|RMSE|MAE|BLEU|ROUGE|ms|秒|提升|降低|显著|优于|表明|结论|局限|不足|实验|测试|准确率|召回率|吞吐|延迟))",
    re.I,
)


def _extract_section_evidence_digest(content: str, budget: int = 750) -> str:
    """Keep opening + data/experiment/conclusion sentences from the middle + ending."""
    text = (content or "").strip()
    if len(text) <= budget:
        return text
    head_len = min(260, budget // 3)
    tail_len = min(160, budget // 5)
    mid_budget = max(120, budget - head_len - tail_len - 12)
    middle = text[head_len : len(text) - tail_len]
    sents = [s.strip() for s in re.split(r"(?<=[。！？；\n])", middle) if s.strip()]
    picked: list[str] = []
    used = 0
    for s in sents:
        if _EVIDENCE_SENT_RE.search(s):
            if used + len(s) > mid_budget:
                continue
            picked.append(s)
            used += len(s)
    mid_str = " ".join(picked).strip()
    if mid_str:
        return f"{text[:head_len]}……{mid_str}……{text[-tail_len:]}"
    return f"{text[:head_len]}……{text[-tail_len:]}"


def build_review_prompt(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    check: dict[str, Any],
    full_text_limit: int = 24000,
    refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    plan = plan_of(project)
    total = sum(len(s.get("content") or "") for s in sections)
    if total <= full_text_limit:
        body = "\n\n".join(f"### {s['heading']}\n{scrub_pii(s.get('content') or '（空）')}" for s in sections)
        body_label = "【全文】"
    else:
        per_sec_budget = max(550, min(1400, full_text_limit // max(1, len(sections))))
        chunks = []
        for s in sections:
            c = scrub_pii(s.get("content") or "")
            excerpt = _extract_section_evidence_digest(c, budget=per_sec_budget) if c else "（空）"
            chunks.append(f"### {s['heading']}\n{excerpt}")
        body = "\n\n".join(chunks)
        body_label = "【各节摘录（全文较长，已保留首尾及中段实验/结论关键句）】"

    cited_evidence = ""
    if refs:
        ev_lines = []
        for i, r in enumerate(refs[:60], 1):
            abs_snip = re.sub(r"\s+", " ", str(r.get("abstract") or "")).strip()[:120]
            ev_lines.append(
                f"[{i}] {r.get('authors') or '佚名'} ({r.get('year') or '年份未知'}). {r.get('title') or ''}"
                + (f" — 摘要：{abs_snip}" if abs_snip else " — （无摘要，请提示人工核对原文）")
            )
        cited_evidence = "\n【已选参考文献证据清单】\n" + "\n".join(ev_lines) + "\n"

    stats = "\n".join(
        f"- {x['heading']}：目标 {x['target_words']} 字，实写 {x['words']} 字"
        for x in check.get("sections", [])
    )
    machine = json.dumps(check.get("issues", []), ensure_ascii=False, indent=1) if check.get("issues") else "（无）"
    prompt = f"""你是流水线第四阶段——{role_info('review')['role']}。请以严格、建设性的审稿人身份审查文稿。

【题目】{project.get('title', '')}
{plan_summary(plan)}

【篇幅统计】
{stats}

【机器质检已发现的问题】
{machine}
{cited_evidence}
{body_label}
{body}

【审查要点】
1. 逻辑：章节之间是否衔接，论证链是否有断点或跳跃；结论是否由前文支撑。
2. 创新点落实：规划中的创新点是否在正文中真正得到论证。
3. 一致性：是否违反全文约束；术语是否统一；不同章节对同一事实/口径的描述是否矛盾。
4. 引用：是否存在引用与文献摘要明显不符、引用集中于少数文献、关键论断缺少文献支撑（无摘要文献标「待人工核对」）。
5. 重复与表达：跨章重复、空泛套话、编造数据的迹象。
只报告确实存在的问题，每条给出可直接执行的修改建议；section 必须使用大纲中的原标题；全文问题 section 留空。

【输出】严格输出一个 JSON 对象（不要 Markdown 代码块）：
{json.dumps(REVIEW_SCHEMA, ensure_ascii=False, indent=1)}
"""
    return {
        "stage": "review",
        **role_info("review"),
        "system": system_prompt("review"),
        "prompt": prompt,
        "output_schema": REVIEW_SCHEMA,
        "response_format": "json",
        "machine_check": check,
    }


# ------------------------------------------------------------------ Stage 5: Edit
def build_section_revision_prompt(
    project: dict[str, Any],
    section: dict[str, Any],
    issues: list[dict[str, Any]],
    ref_count: int,
) -> str:
    plan = plan_of(project)
    issue_txt = "\n".join(
        f"- [{i.get('type', '')}] {i.get('detail', '')} → 建议：{i.get('fix', '')}" for i in issues
    ) or "- 通读润色：统一术语、去除套话、增强段落衔接"
    cite_rule = (
        f"保留原有有效引用角标，编号只能取 1-{ref_count}，不得新增未给出的文献。"
        if ref_count else "正文不得出现 [n] 引用角标。"
    )
    return f"""你是流水线第五阶段——{role_info('edit')['role']}。请按审稿意见返修下面这一节。

【题目】{project.get('title', '')}
{plan_summary(plan)}

【本节】{section['heading']}（目标约 {section.get('target_words', 600)} 字）
【审稿意见】
{issue_txt}

【现有正文】
{scrub_pii(section.get('content') or '（空）')}

【返修要求】
1. 逐条落实审稿意见；未被指出问题的内容尽量保留原意与表述。
2. {cite_rule}
3. 严格遵守术语表与全文约束；不编造数据与文献。
4. 篇幅控制在目标字数 ±15%；段间空一行；不使用列表符号与加粗。

【输出】只输出返修后的本节完整正文，不要标题、不要说明。
"""


ABSTRACT_SCHEMA = {
    "abstract_zh": "中文摘要（250-400 字，含目的、方法、发现、结论）",
    "keywords_zh": "关键词1；关键词2；关键词3；关键词4",
    "abstract_en": "English abstract faithful to the Chinese version",
    "keywords_en": "keyword1; keyword2; keyword3; keyword4",
}


def build_abstract_prompt(project: dict[str, Any], sections: list[dict[str, Any]]) -> str:
    plan = plan_of(project)
    total = sum(len(s.get("content") or "") for s in sections)
    if total <= 16000:
        body = "\n\n".join(f"### {s['heading']}\n{scrub_pii(s.get('content') or '')}" for s in sections)
    else:
        per_sec = max(500, min(1400, 15500 // max(1, len(sections))))
        body = "\n\n".join(
            f"### {s['heading']}\n{_extract_section_evidence_digest(scrub_pii(s.get('content') or ''), budget=per_sec)}"
            for s in sections
        )
    owner = str(project.get("user_id") or "local")
    tpl = templates.get_template(project.get("school_template"), user_id=owner)
    max_abs = int(tpl["abstract_max_chars"]) if (tpl.get("school_name") == "贵州师范大学" and tpl.get("abstract_max_chars")) else None
    len_hint = f"中文摘要严格控制在 {max_abs} 字以内；" if max_abs else ""
    schema = {
        **ABSTRACT_SCHEMA,
        "abstract_zh": (
            f"中文摘要（严格不超过 {max_abs} 字，含目的、方法、发现、结论）"
            if max_abs
            else ABSTRACT_SCHEMA["abstract_zh"]
        ),
    }
    return f"""请为下面的文稿撰写中英文摘要与关键词。

【题目】{project.get('title', '')}
【文种】{project.get('doc_type', '毕业初稿')}
{plan_summary(plan)}

【正文】
{body}

要求：{len_hint}摘要忠实于正文，包含研究目的、方法、主要发现与结论；不引入正文未出现的数据；不使用引用角标；
关键词 3-5 个，使用术语表中的规范写法。英文摘要须与中文摘要内容一致。

【输出】严格输出一个 JSON 对象（不要 Markdown 代码块）：
{json.dumps(schema, ensure_ascii=False, indent=1)}
"""


EDIT_SUBMIT_SCHEMA = {
    "sections": {"章节标题（与大纲一致）": "返修后的完整正文"},
    "abstract": ABSTRACT_SCHEMA,
    "auto_fix_terms": True,
}


def build_edit_stage_prompt(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    review: dict[str, Any],
    check: dict[str, Any],
    ref_count: int,
    *,
    mode: str = "agent",
) -> dict[str, Any]:
    """External-agent (Mode B) edit stage brief: supports both API agent mode and manual chat paste mode."""
    issues = list(review.get("issues") or []) + [
        i for i in check.get("issues", []) if i.get("type") not in ("引用",)
    ]
    issue_txt = json.dumps(issues, ensure_ascii=False, indent=1) if issues else "（无）"
    outline = outline_text(sections)
    if mode == "manual":
        body_block = "\n\n".join(
            f"### {s['heading']}（约 {len((s.get('content') or '').strip())} 字符）\n{scrub_pii(s.get('content') or '（空）')}"
            for s in sections
        )
        task_1 = f"1. 对存在问题的章节逐条返修（以下已附上全部章节正文），保留有效引用角标（编号 1-{ref_count}），遵守术语表与全文约束，不编造数据。"
        source_block = f"\n【当前章节正文】\n{body_block}\n"
    else:
        task_1 = (
            f"1. 对存在问题的章节逐条返修（读取对应章节正文：GET /api/v1/projects/{project['id']}），"
            f"保留有效引用角标（编号 1-{ref_count}），遵守术语表与全文约束，不编造数据。"
        )
        source_block = ""

    prompt = f"""你是流水线第五阶段——{role_info('edit')['role']}。前四个阶段的产物都汇总在这里。

【题目】{project.get('title', '')}
{plan_summary(plan_of(project))}

【大纲】
{outline}

【审稿与机器质检问题】
{issue_txt}
{source_block}
【你的任务】
{task_1}
2. 撰写中英文摘要与关键词。
3. 只提交需要修改的章节，键为大纲中的原标题。

系统会在提交后自动统一术语、清理越界角标、按首次出现顺序重排引用编号。

【输出】严格输出一个 JSON 对象（不要 Markdown 代码块）：
{json.dumps(EDIT_SUBMIT_SCHEMA, ensure_ascii=False, indent=1)}
"""
    return {
        "stage": "edit",
        "mode": mode,
        **role_info("edit"),
        "system": system_prompt("edit"),
        "prompt": prompt,
        "output_schema": EDIT_SUBMIT_SCHEMA,
        "response_format": "json",
        "machine_check": check,
    }


def build_polish_prompt(
    project: dict[str, Any],
    section: dict[str, Any],
    selected_text: str,
    action: str = "polish",
    instruction: str = "",
    context_before: str = "",
    context_after: str = "",
    refs: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    action_map = {
        "polish": "学术润色：提升书面表达严谨度与逻辑流畅性，去除口语化与空泛套话，保留原意与数据。",
        "expand": "适度扩写：在不编造实验数据的前提下，补充机制阐释、论证过渡或分析层次（篇幅增加约 30%-60%）。",
        "shorten": "精简压缩：去除冗余修饰与重复表达，保留核心论点、数据与引用角标（篇幅缩短约 25%-40%）。",
        "cite": "补充引文：仅从下方已选文献清单中挑选确实相关的条目，在合适论断处插入 [n] 角标，严禁编造编号。",
        "custom": f"按指定意见改写：{instruction.strip() or '优化表达与论证'}",
    }
    goal = action_map.get(action, action_map["polish"])
    if action != "custom" and instruction.strip():
        goal += f" 补充要求：{instruction.strip()}"
    ref_block = ""
    if refs:
        lines = [
            f"[{i}] {r.get('authors') or '佚名'} ({r.get('year') or ''}). {r.get('title') or ''}"
            for i, r in enumerate(refs[:40], 1)
        ]
        ref_block = "\n【可选文献列表（仅允许使用这些真实编号）】\n" + "\n".join(lines) + "\n"
    prompt = f"""请仅针对下面【待修改片段】执行局部修改，不要改写前后上下文，也不要输出多余解释。

【题目】{project.get('title', '')}
【所在章节】{section.get('heading', '')}
{plan_summary(plan_of(project))}
{ref_block}
【修改目标】{goal}

【上文参考（只读，不要输出）】
{scrub_pii(context_before[-300:]) or '（无）'}

【待修改片段】
{scrub_pii(selected_text)}

【下文参考（只读，不要输出）】
{scrub_pii(context_after[:300]) or '（无）'}

【硬性要求】
1. 仅输出修改后的片段正文，不要加引号、不要标题、不要开场白或修改说明。
2. 保留原有真实数字、公式、代码及有效引用编号；若原片段无引用且非“补充引文”任务，不要随意编造 [n]。
"""
    return {"system": system_prompt("edit"), "prompt": prompt}


def build_continue_prompt(
    project: dict[str, Any],
    section: dict[str, Any],
    draft_text: str,
    refs: list[dict[str, Any]] | None = None,
    sections: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    ref_block = ""
    if refs:
        ref_block = f"\n可用文献编号范围：1-{len(refs)}（严禁编造）。"
    sec_list = [s for s in (sections or []) if s]
    if len(sec_list) > 1:
        sec_lines = "\n".join(
            f"- ### {s.get('heading', '')}（目标约 {s.get('target_words', 800)} 字）"
            for s in sec_list
        )
        prompt = f"""下面这组多章节正文因输出长度限制被中途截断，请紧接着残稿末尾**无缝续写**剩余内容，直到所有目标章节完整收尾。

【题目】{project.get('title', '')}
【本批目标章节清单】
{sec_lines}{ref_block}

【已生成的残稿末尾】
{scrub_pii(draft_text[-3000:])}

【硬性要求】
1. 直接从断点之后续写当前未完章节，不要重复已经写出的句子。
2. 当需要开始写清单中的后续章节时，必须另起一行并使用与清单完全一致的「### 标题」作为开头，严禁把后续章节正文混入前一节。
3. 保持文风、术语、格式一致，不要输出任何额外说明或开场白。
"""
        return {"system": system_prompt("write"), "prompt": prompt}

    prompt = f"""下面这一节正文因输出长度限制被中途截断，请紧接着末尾**无缝续写**剩余内容，直至本节论证自然完整收尾。

【题目】{project.get('title', '')}
【章节】{section.get('heading', '')}（目标约 {section.get('target_words', 800)} 字）{ref_block}

【已生成的残稿末尾】
{scrub_pii(draft_text[-2200:])}

【硬性要求】
1. 直接从断点之后续写，不要重复前面已经写出的句子。
2. 不要输出章节标题、不要开场白或结语说明。
3. 保持文风、术语、格式一致。
"""
    return {"system": system_prompt("write"), "prompt": prompt}
