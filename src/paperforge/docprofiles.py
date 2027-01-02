"""Academic document profiles (7 Chinese academic genres).

Each profile defines custom input fields, genre-specific writing constraints,
and a neutral default outline skeleton for quick bootstrapping.
"""
from __future__ import annotations

from typing import Any


def _field(key: str, label: str, placeholder: str = "", multiline: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "placeholder": placeholder, "multiline": multiline}


PROFILES: dict[str, dict[str, Any]] = {
    "毕业初稿": {
        "desc": "本科/硕博学位论文：完整研究闭环（绪论—综述—方法/设计—分析/实验—结论）",
        "fields": [
            _field("college", "学院", "如：经济管理学院 / 计算机学院 / 教育学院"),
            _field("major", "学科/专业", "如：经济学 / 计算机科学与技术 / 教育学"),
            _field("grade", "年级", "如：2023级"),
            _field("student_name", "学生姓名", ""),
            _field("student_id", "学号", ""),
            _field("thesis_code", "校内论文代码", "10位编码：A/B/C+1/2/3+学院2位+专业4位+方向2位"),
            _field("subtitle", "副标题（可选）", "位于主标题下方，导出自动加“——”"),
            _field("advisor", "指导教师（含职称）", "如：王教授（教授）"),
            _field("completion_date", "完成时间", "如：2027 年 5 月 15 日"),
            _field("school_req", "学校/学院规范要求", "格式、章节要求、查重或引用要求", True),
        ],
        "writing_hint": (
            "按规范学位论文体例写作：问题界定清晰、文献评述有批判性、方法/设计交代可复现、"
            "论证层层递进、结论与前文发现严格呼应。"
        ),
        "outline": [
            ("一、绪论", ["研究背景与问题提出", "研究意义", "研究内容与方法"]),
            ("二、文献综述与理论基础", ["核心概念界定", "国内外研究现状", "既有研究述评"]),
            ("三、研究设计与方法", ["总体研究框架", "数据/对象与方法选择", "核心模型或方案设计"]),
            ("四、分析、实现与结果讨论", ["主要分析或实验结果", "进一步讨论与稳健性分析"]),
            ("五、结论与展望", ["主要研究结论", "研究局限与未来展望"]),
        ],
    },
    "开题报告": {
        "desc": "开题报告：选题意义、研究动态、思路/方法/技术路线、三阶段进度与参考文献",
        "fields": [
            _field("college", "学院", "如：经济管理学院 / 计算机学院 / 教育学院"),
            _field("major", "学科/专业"),
            _field("grade", "年级/级别", "如：2023级"),
            _field("student_name", "学生姓名"),
            _field("student_id", "学号"),
            _field("advisor", "指导教师姓名"),
            _field("advisor_title", "职称/学位", "如：副教授 / 博士"),
            _field("basis", "选题的理论与实际意义", "背景、理论意义与实践意义", True),
            _field("content", "拟研究内容与关键问题", "分点列出主要内容与 3-4 个关键问题", True),
            _field("method", "研究方法与技术路线", "说明各方法的概念及具体使用方式、理论与实践可行性", True),
            _field("schedule", "总体安排与进度计划", "准备阶段 → 实施阶段 → 收尾阶段"),
            _field("expected", "预期成果", "如：学位论文1篇、原型系统或调研报告"),
        ],
        "writing_hint": (
            "按高校开题报告标准体例写作：覆盖①选题背景与理论/实际意义；②国内外研究动态与客观述评"
            "（指出已有研究贡献与不足，规范标注引用）；③研究目标、对象、内容及 3-4 个拟解决关键问题；"
            "④研究思路、具体方法（说明概念及如何运用）、技术路线与理论/实践可行性；⑤准备/实施/收尾"
            "三阶段进度安排；⑥参考文献不少于 10 篇且兼顾最新文献与外文文献。务实可执行，不用已完成论文口吻。"
        ),
        "outline": [
            ("一、选题的理论与实际意义", ["选题背景与来源", "理论意义", "实际意义"]),
            ("二、国内外研究动态、趋势及评述", ["核心概念与国内研究现状", "国外研究现状", "研究述评与发展趋势"]),
            ("三、研究方案与技术路线", ["研究目标、内容与拟解决的关键问题", "研究思路、方法与可行性分析", "技术路线"]),
            ("四、总体安排与进度计划", []),
            ("五、预期成果", []),
        ],
    },
    "设计方案报告": {
        "desc": "毕业设计方案报告（毕业设计类开题前必交，约1500字）：发展历程—设计内容—功能—风格—思路—总结",
        "fields": [
            _field("college", "学院", "如：经济管理学院 / 计算机学院 / 教育学院"),
            _field("major", "专业", "如：软件工程 / 法学 / 经济学"),
            _field("grade", "年级", "如：2023级"),
            _field("student_name", "学生姓名"),
            _field("student_id", "学号"),
            _field("thesis_code", "学科代码", "如：08090600"),
            _field("advisor", "指导教师（含职称）"),
            _field("completion_date", "提交时间", "如：2026年9月30日"),
            _field("tech_stack", "拟用工具与技术栈", "如：Vue 3、Spring Boot、MySQL、Figma / Unity 等", True),
        ],
        "writing_hint": (
            "按毕业设计方案报告体例写作（建议约 1500 字，务实具体、面向工程/作品落地）："
            "依次交代系统/领域发展历程与应用范围、拟用开发工具与制作方法、设计内容与应用场景、"
            "核心功能与开发分析、网页/界面布局与交互风格、设计思路与后台数据库/架构实现流程，最后简明总结。"
        ),
        "outline": [
            ("一、发展历程、应用范围与制作方法", ["领域发展历程", "应用范围", "开发工具与制作方法"]),
            ("二、设计内容与应用场景", ["核心设计内容", "应用场景分析"]),
            ("三、软件功能与开发分析", ["核心功能设计", "关键技术实现与注意事项"]),
            ("四、设计风格与布局交互", ["视觉风格与页面布局", "交互设计原则"]),
            ("五、设计思路与实现流程", ["总体构思与架构设计", "前台界面与后台数据库设计", "运行与调试计划"]),
            ("六、总结", []),
        ],
    },
    "课程文章": {
        "desc": "课程论文：聚焦单一议题的紧凑学术论述（引言—综述—分析—结论）",
        "fields": [
            _field("course", "课程名称"),
            _field("teacher", "任课教师"),
            _field("requirement", "课程/评分要求", "主题范围、字数与参考文献要求", True),
        ],
        "writing_hint": (
            "按课程论文体例写作：问题聚焦、论证连贯、文献引用规范，紧扣课程评分要求，"
            "避免面面俱到的空泛综述。"
        ),
        "outline": [
            ("一、引言", ["问题提出", "研究意义"]),
            ("二、文献回顾与理论视角", ["核心概念", "相关研究述评"]),
            ("三、分析框架与主体论证", ["分析路径", "核心论证与案例/证据"]),
            ("四、结论与思考", ["主要结论", "不足与延伸思考"]),
        ],
    },
    "文献综述": {
        "desc": "文献综述（毕业论文类开题前必交，约2000字，参考文献≥10篇）：前言—正文—总结",
        "fields": [
            _field("college", "学院", "如：经济管理学院 / 计算机学院 / 教育学院"),
            _field("major", "专业"),
            _field("grade", "年级"),
            _field("student_name", "学生姓名"),
            _field("student_id", "学号"),
            _field("thesis_code", "学科代码"),
            _field("advisor", "指导教师（含职称）"),
            _field("completion_date", "提交时间"),
            _field("scope", "综述主题范围"),
            _field("span", "文献时间跨度", "如：2019—2026"),
            _field("count", "目标文献数量", "如：15（原则上不少于10篇）"),
            _field("dims", "分类/综述维度", "如：理论演进、方法流派、应用场景"),
        ],
        "writing_hint": (
            "按独立综述性论文体例写作（建议约 2000 字，正式学术参考文献不少于 10 篇，不使用非学术/未发表文献）："
            "含题目、前言（说明论题、目的、检索范围与时间跨度）、正文（按时间/层次/论点组织，分类比较评述）、"
            "总结（归纳已有成果意义与不足，引出本研究目标），并在正文中准确标注引用序号。"
        ),
        "outline": [
            ("一、前言", ["综述背景与论题界定", "文献检索目的、范围与组织逻辑"]),
            ("二、核心概念与理论脉络", ["概念界定", "研究演进脉络"]),
            ("三、主题研究进展", ["主流路径与代表性观点", "方法比较与争议焦点"]),
            ("四、研究评述与不足", ["已有成果价值", "研究不足与切入点"]),
            ("五、总结与研究目标", []),
        ],
    },
    "期刊文稿": {
        "desc": "学术期刊投稿初稿：高信息密度（引言—相关工作—方法—结果—讨论—结论）",
        "fields": [
            _field("journal", "目标期刊"),
            _field("column", "拟投栏目"),
            _field("word_limit", "字数上限", "如：8000"),
            _field("format_req", "投稿规范要求", "摘要结构、图表风格、引用体例", True),
        ],
        "writing_hint": (
            "按期刊论文体例写作：开篇迅速切入研究缺口与核心贡献，信息密度高，减少教科书式背景铺垫，"
            "严格遵守目标字数与学术表达克制性。"
        ),
        "outline": [
            ("一、引言", []),
            ("二、相关研究", []),
            ("三、研究方法", []),
            ("四、结果与分析", []),
            ("五、讨论与结论", []),
        ],
    },
    "任务书": {
        "desc": "毕业设计/科研任务书：来源、目标、内容要求、进度与成果清单",
        "fields": [
            _field("source", "任务来源"),
            _field("goal", "任务目标"),
            _field("content", "主要任务与技术指标", "", True),
            _field("schedule", "阶段进度安排"),
            _field("expected", "提交成果清单"),
            _field("advisor", "指导教师"),
        ],
        "writing_hint": (
            "按任务书体例写作：条目清晰、要求明确、语言精炼务实，突出可执行目标、阶段节点与交付物，"
            "避免长篇学术议论。"
        ),
        "outline": [
            ("一、任务来源与目标", ["任务来源", "主要目标"]),
            ("二、主要研究内容与要求", ["研究内容", "规范与指标要求"]),
            ("三、工作进度安排", []),
            ("四、预期提交成果", []),
        ],
    },
    "实践报告": {
        "desc": "社会/专业实践报告：概况—实践过程—问题与对策—收获反思—总结",
        "fields": [
            _field("unit", "实践单位"),
            _field("period", "实践时间"),
            _field("position", "实践岗位/角色"),
            _field("content", "核心实践工作", "", True),
            _field("harvest", "体会与反思", "", True),
        ],
        "writing_hint": (
            "按实践报告体例写作：结合真实实践单位、岗位职责与具体任务进行第一人称叙述与反思，"
            "突出实践问题、解决措施与个人能力成长，避免生搬硬套学术论文腔。"
        ),
        "outline": [
            ("一、实践概况", ["实践单位与背景", "时间与岗位职责"]),
            ("二、实践内容与过程", ["主要工作内容", "典型任务与实施过程"]),
            ("三、发现的问题与改进对策", ["存在的问题", "可行对策建议"]),
            ("四、实践收获与体会", []),
            ("五、总结", []),
        ],
    },
}

_CN = "一二三四五六七八九十"


def _cn(i: int) -> str:
    return _CN[i - 1] if 1 <= i <= 10 else str(i)


def get_profile(doc_type: str | None) -> dict[str, Any]:
    return PROFILES.get(doc_type or "毕业初稿") or PROFILES["毕业初稿"]


def list_profiles() -> dict[str, dict[str, Any]]:
    return {
        k: {
            "desc": v["desc"],
            "fields": v["fields"],
            "writing_hint": v["writing_hint"],
        }
        for k, v in PROFILES.items()
    }


def writing_hint(doc_type: str | None) -> str:
    return str(get_profile(doc_type).get("writing_hint") or "")


_COVER_PII_KEYS = {
    "student_name", "student_id", "advisor", "teacher", "author_en",
    "college", "class_name", "submit_date", "thesis_code", "phone", "email",
}


def format_doc_fields(project: dict[str, Any], *, for_llm: bool = False) -> str:
    meta = project.get("meta")
    if not isinstance(meta, dict):
        return ""
    vals = meta.get("doc_fields")
    if not isinstance(vals, dict) or not vals:
        return ""
    from .docs_io import scrub_pii

    prof = get_profile(project.get("doc_type"))
    lines = []
    for f in prof.get("fields", []):
        key = str(f.get("key") or "")
        if for_llm and key in _COVER_PII_KEYS:
            continue
        v = str(vals.get(key) or "").strip()
        if v:
            if for_llm:
                v = scrub_pii(v)
            if v:
                lines.append(f"- {f['label']}：{v}")
    return "\n".join(lines)


def default_outline(doc_type: str | None, total_words: int = 10000) -> list[dict[str, Any]]:
    """Build a balanced neutral outline skeleton whose target words match total_words."""
    plan = get_profile(doc_type).get("outline") or PROFILES["毕业初稿"]["outline"]
    target = max(600, int(total_words))
    budget = max(500, int(target * 0.96))

    # For compact documents (e.g. 1500/2000 words), drop optional sub-headings so each section stays meaningful
    min_per_node = 150
    total_slots = sum(1 + len(subs) if subs else 1 for _, subs in plan)
    keep_subs = (budget // max(1, total_slots)) >= min_per_node

    weights = []
    for heading, subs in plan:
        w = 0.75 if any(k in heading for k in ("绪论", "引言", "结论", "总结", "展望", "成果")) else 1.0
        if keep_subs:
            w += 0.2 * len(subs)
        weights.append(w)
    wsum = sum(weights) or 1.0

    nodes: list[dict[str, Any]] = []
    for (heading, subs), w in zip(plan, weights):
        chap_words = max(100, int(round(budget * w / wsum)))
        if not subs or not keep_subs:
            nodes.append({"level": 1, "heading": heading, "words": chap_words, "intent": ""})
            continue
        lead = max(80, min(320, int(round(chap_words * 0.14))))
        remain = max(100 * len(subs), chap_words - lead)
        per = max(100, int(round(remain / len(subs))))
        nodes.append({"level": 1, "heading": heading, "words": lead, "intent": "章首过渡与导语"})
        for j, sub in enumerate(subs, 1):
            nodes.append({
                "level": 2,
                "heading": f"（{_cn(j)}）{sub}",
                "words": per,
                "intent": "",
            })

    # Re-scale proportionally so sum matches target exactly (within rounding)
    cur_sum = sum(n["words"] for n in nodes)
    if cur_sum > 0 and abs(cur_sum - target) / target > 0.05:
        scale = target / cur_sum
        for n in nodes:
            n["words"] = max(80, int(round(n["words"] * scale)))
    diff = target - sum(n["words"] for n in nodes)
    if nodes and abs(diff) > 0:
        largest = max(nodes, key=lambda x: x["words"])
        if largest["words"] + diff >= 80:
            largest["words"] += diff
    return nodes
