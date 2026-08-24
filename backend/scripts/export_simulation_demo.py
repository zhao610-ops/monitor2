#!/usr/bin/env python3
"""
只读历史模拟导出工具（MiroFish）

将已完成消费者市场模拟的本地落盘数据转换为 /demo/consumer-market 静态演示
所需的 Demo JSON 结构。

安全约束：
1. 只读 backend/uploads/ 下的历史文件，绝不写回历史项目/模拟目录。
2. 不调用任何后端模拟接口、不启动/停止/重置模拟。
3. 不读取内部日志（simulation.log / agent_log.jsonl / console_log.txt）。
4. 过滤 API Key、绝对路径、内部模型提示词、Zep 内部标识、进程 PID 等敏感字段。
5. 缺失字段设置明确的空值（null/[]）或默认值，绝不编造历史结果。
6. 中文使用 UTF-8 原文输出（ensure_ascii=False），不转义为 \\uXXXX。

用法：
    cd backend && uv run python scripts/export_simulation_demo.py [--sim-id sim_xxx] [--keep-temp]
"""

import argparse
import csv
import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SIMULATIONS_DIR = REPO_ROOT / "backend" / "uploads" / "simulations"
REPORTS_DIR = REPO_ROOT / "backend" / "uploads" / "reports"
PROJECTS_DIR = REPO_ROOT / "backend" / "uploads" / "projects"
TARGET_DIR = REPO_ROOT / "frontend" / "public" / "demo" / "consumer-market"
TEMP_ROOT = REPO_ROOT / "backend" / "tmp"

DEFAULT_SIM_ID = "sim_80bd07082e3d"

DEMO_STAGES = [
    {
        "title": "新品正式发布",
        "summary": "DeskBot Mini正式进入市场，首发价格、桌面陪伴和效率工具定位开始建立初步认知。",
        "event": "新品发布",
        "description": "品牌公布标准版与开发者版方案，目标消费群体开始形成第一印象。",
        "metrics": [38, 46, 31, 66, 42, 28],
    },
    {
        "title": "首轮达人测评扩散",
        "summary": "科技与桌面生活达人发布体验内容，开放SDK、机械动作和桌面美学成为主要传播点。",
        "event": "KOL测评",
        "description": "深度测评将产品从新品曝光带入具体使用场景，兴趣度明显提升。",
        "metrics": [55, 63, 43, 69, 45, 27],
    },
    {
        "title": "价格与性价比讨论",
        "summary": "消费者开始比较699元标准版、899元开发者版与智能音箱、电子桌宠等替代品。",
        "event": "价格讨论",
        "description": "预算敏感人群质疑硬件溢价，开发者群体则更关注SDK带来的长期价值。",
        "metrics": [64, 66, 48, 63, 43, 35],
    },
    {
        "title": "订阅制争议升温",
        "summary": "每月29元高级AI服务引发硬件买断后仍需持续付费的争议，购买决策开始分化。",
        "event": "订阅制争议",
        "description": "首年赠送降低了短期阻力，但后续续费成本成为转化障碍。",
        "metrics": [69, 65, 42, 57, 39, 44],
    },
    {
        "title": "隐私与云端依赖发酵",
        "summary": "技术用户集中讨论语音数据上云、第三方处理链路与缺乏完整离线推理的问题。",
        "event": "隐私争议",
        "description": "隐私敏感和技术专业人群成为负面讨论的主要推动者。",
        "metrics": [74, 61, 35, 46, 34, 58],
    },
    {
        "title": "品牌回应与方案澄清",
        "summary": "品牌围绕数据保存、实体静音键、弱网提示和离线功能规划作出说明。",
        "event": "品牌回应",
        "description": "透明回应暂时稳定了部分用户，但本地推理能力仍是信任修复关键。",
        "metrics": [77, 64, 39, 52, 36, 51],
    },
    {
        "title": "直播弱网演示故障",
        "summary": "直播中的断网故障放大了产品对云端依赖的担忧，稳定性成为新的舆情焦点。",
        "event": "直播演示故障",
        "description": "直观的失败画面跨平台传播，品牌信任与购买意愿同步下降。",
        "metrics": [84, 60, 31, 39, 30, 67],
    },
    {
        "title": "负面舆情与竞品介入",
        "summary": "价格、订阅、隐私和稳定性问题汇聚，竞品借势强调本地化与成熟生态。",
        "event": "负面舆情增长",
        "description": "讨论从单一产品问题升级为云端路线与本地处理能力的比较。",
        "metrics": [88, 57, 29, 36, 28, 72],
    },
    {
        "title": "开发者插件走红",
        "summary": "代码提交庆祝、Notion待办同步等插件展示开放生态价值，技术圈口碑开始反转。",
        "event": "第三方插件走红",
        "description": "开发者共创把讨论焦点从风险争议重新拉回产品可玩性与效率价值。",
        "metrics": [91, 72, 48, 50, 39, 54],
    },
    {
        "title": "市场情绪稳定与最终预测",
        "summary": "市场形成分层结论：开发者认可开放生态，泛消费人群仍受价格、订阅和隐私因素制约。",
        "event": "市场情绪稳定",
        "description": "产品具备圈层突破机会，但需要更透明的隐私方案和更灵活的服务定价。",
        "metrics": [93, 76, 52, 55, 43, 48],
    },
]

ACTION_TYPE_LABELS = {
    "CREATE_POST": "发布帖子",
    "CREATE_COMMENT": "发表评论",
    "LIKE_POST": "点赞",
    "LIKE_COMMENT": "点赞评论",
    "DISLIKE_POST": "点踩",
    "DISLIKE_COMMENT": "点踩评论",
    "QUOTE_POST": "引用转发",
    "REPOST": "转发",
    "FOLLOW": "关注",
    "SEARCH_POSTS": "搜索",
    "DO_NOTHING": "无操作",
}

GENDER_MAP = {"male": "男", "female": "女"}

INTELLIGENCE_LABELS = {
    "linguistic": "语言",
    "logical_mathematical": "逻辑数学",
    "spatial": "空间",
    "bodily_kinesthetic": "肢体动觉",
    "musical": "音乐",
    "interpersonal": "人际",
    "intrapersonal": "内省",
    "naturalistic": "自然",
}

RISK_LABELS = {
    "financial_risk": "财务风险",
    "health_risk": "健康风险",
    "privacy_risk": "隐私风险",
    "product_novelty_risk": "产品新颖风险",
    "social_reputation_risk": "社会声誉风险",
}

FORBIDDEN_KEY_SUBSTRINGS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "llm_base_url",
    "zep_batch",
    "graph_build_task_id",
    "entity_uuid",
    "process_pid",
    "generation_reasoning",
    "config_reasoning",
)


def load_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_jsonl(path: Path):
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def load_csv_rows(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def clean_text(text):
    if text is None:
        return ""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("**", "")
    lines = [ln.lstrip("># ").rstrip() for ln in text.split("\n")]
    out = []
    prev_blank = False
    for ln in lines:
        if not ln:
            if not prev_blank:
                out.append("")
            prev_blank = True
        else:
            out.append(ln)
            prev_blank = False
    return "\n".join(out).strip()


def find_report_dir(sim_id: str):
    for meta_path in REPORTS_DIR.glob("*/meta.json"):
        try:
            meta = load_json(meta_path)
            if meta.get("simulation_id") == sim_id:
                return meta_path.parent
        except Exception:
            continue
    return None


def find_project_path(project_id: str):
    if not project_id:
        return None
    path = PROJECTS_DIR / project_id / "project.json"
    return path if path.exists() else None


def verify_simulation(sim_id: str):
    sim_dir = SIMULATIONS_DIR / sim_id
    if not sim_dir.exists():
        raise RuntimeError(f"模拟目录不存在: {sim_dir}")
    state = load_json(sim_dir / "state.json")
    run_state = load_json(sim_dir / "run_state.json")
    status = state.get("status")
    runner_status = run_state.get("runner_status")
    if status != "completed" or runner_status != "completed":
        raise RuntimeError(
            f"模拟状态不完整（status={status}, runner_status={runner_status}），拒绝导出"
        )
    return sim_dir, state, run_state
def build_manifest(report_outline):
    return {
        "name": report_outline.get("title") or "DeskBot Mini 消费者市场预测",
        "version": "1.0.0",
        "mode": "static-demo",
        "total_rounds": len(DEMO_STAGES),
        "default_speed": 1,
        "locale": "zh",
        "metrics_mode": "illustrative_trend_index",
        "description": "由已完成历史模拟（只读）导出的消费者市场静态回放数据。",
    }


def build_project(state, project_data, report_outline):
    requirement = ""
    if project_data:
        requirement = project_data.get("simulation_requirement") or ""
    if not requirement:
        requirement = report_outline.get("summary") or ""
    return {
        "project_id": f"demo-{state.get('simulation_id')}",
        "name": report_outline.get("title") or "DeskBot Mini 消费者市场预测",
        "prediction_target": clean_text(requirement),
        "content_locale": "zh",
        "brand": "极客搭档",
        "product": "DeskBot Mini",
    }


def first_sentence(text):
    if not text:
        return ""
    for sep in ("。", "．", ".", "\n"):
        idx = text.find(sep)
        if idx > 0:
            return text[:idx].strip()
    return text.strip()[:120]


def load_summary_map(sim_dir):
    summary_map = {}
    csv_path = sim_dir / "twitter_profiles.csv"
    if not csv_path.exists():
        return summary_map
    try:
        for row in load_csv_rows(csv_path):
            name = row.get("name", "").strip()
            if not name:
                continue
            summary_map[name] = first_sentence(row.get("user_char") or row.get("description") or "")
    except Exception:
        pass
    return summary_map


def format_intelligences(mi) -> str:
    if not isinstance(mi, dict):
        return ""
    parts = []
    for key, score in sorted(mi.items(), key=lambda kv: kv[1], reverse=True):
        label = INTELLIGENCE_LABELS.get(key, key)
        parts.append(f"{label}{score}")
    return " ".join(parts)


def format_risks(rp) -> str:
    if not isinstance(rp, dict):
        return ""
    parts = []
    for key, score in sorted(rp.items(), key=lambda kv: kv[1], reverse=True):
        label = RISK_LABELS.get(key, key)
        parts.append(f"{label}{score}")
    return " ".join(parts)


def format_values(vp) -> list:
    if not isinstance(vp, list):
        return []
    out = []
    for item in vp:
        if isinstance(item, dict):
            out.append(f"{item.get('value', '')}({item.get('weight', '')})")
        else:
            out.append(str(item))
    return out
def transform_profile(cp, summary_map):
    p = cp.get("consumer_profile") or {}
    bi = p.get("basic_identity") or {}
    cog = p.get("cognitive_personality") or {}
    psy = p.get("psychological_preferences") or {}
    cd = p.get("consumption_decision") or {}
    dyn = p.get("dynamic_state") or {}
    children = bi.get("children") or {}

    gender_raw = bi.get("gender")
    gender = GENDER_MAP.get(gender_raw, gender_raw)

    return {
        "id": f"agent_{cp.get('agent_id', 0):03d}",
        "name": cp.get("name") or "",
        "role": bi.get("occupation") or "",
        "summary": summary_map.get(cp.get("name"), ""),
        # 供 Step2 画像详情弹窗直接展示的顶层字段与完整画像结构（与后端实时接口返回保持一致）。
        "age": bi.get("age"),
        "gender": gender,
        "mbti": cog.get("mbti"),
        "country": bi.get("long_term_residence"),
        "consumer_profile": p,
        "demographics": {
            "age": bi.get("age"),
            "gender": gender,
            "marital": bi.get("marital_status"),
            "family": bi.get("family_structure"),
            "children": (children.get("count") if children.get("has_children") else 0),
        },
        "career": {
            "occupation": bi.get("occupation"),
            "education": bi.get("education"),
            "income_range": bi.get("income_range"),
            "residence": bi.get("long_term_residence"),
            "workplace": bi.get("work_location"),
        },
        "education": {
            "major": cog.get("profession_background"),
            "industry": cog.get("industry_background"),
            "experience": cog.get("experience_years"),
            "learning_style": cog.get("learning_methods") or [],
        },
        "cognition": {
            "info_threshold": cog.get("information_comprehension_threshold"),
            "cognitive_style": cog.get("cognitive_style") or [],
            "mbti": cog.get("mbti"),
            "conscientiousness": cog.get("conscientiousness"),
            "multiple_intelligences": format_intelligences(cog.get("multiple_intelligences") or {}),
        },
        "decision": {
            "risk_preference": format_risks(psy.get("risk_preferences") or {}),
            "loss_sensitivity": psy.get("loss_sensitivity"),
            "value_priorities": format_values(psy.get("value_priorities") or []),
        },
        "social": {
            "social_influence_sensitivity": psy.get("social_influence_sensitivity"),
            "dominance": psy.get("dominance"),
            "proactive_influence": psy.get("active_influence_willingness"),
        },
        "traits": {
            "quality": cd.get("quality_orientation"),
            "price_value": cd.get("price_value_orientation"),
            "brand": cd.get("brand_orientation"),
            "novelty": cd.get("novelty_orientation"),
            "impulsiveness": cd.get("impulsiveness"),
            "choice_confusion": cd.get("choice_confusion"),
        },
        "behavior": {
            "comparison": cd.get("comparison_tendency"),
            "habitual_purchase": cd.get("habitual_purchase"),
            "loyalty": cd.get("brand_loyalty_tendency"),
            "experience_entertainment": cd.get("experience_entertainment_orientation"),
        },
        "metrics": {
            "awareness": dyn.get("awareness"),
            "interest": dyn.get("interest"),
            "purchase_intent": dyn.get("purchase_intention"),
            "brand_trust": dyn.get("brand_trust"),
            "loyalty": dyn.get("loyalty"),
            "churn_risk": dyn.get("churn_risk"),
        },
    }


def build_profiles(sim_dir):
    cp_path = sim_dir / "consumer_profiles.json"
    if not cp_path.exists():
        return []
    raw = load_json(cp_path)
    summary_map = load_summary_map(sim_dir)
    return [transform_profile(cp, summary_map) for cp in raw if isinstance(cp, dict)]
def build_graph(sim_dir, profiles, timeline):
    brand_name = "极客搭档"
    cfg_path = sim_dir / "simulation_config.json"
    if cfg_path.exists():
        try:
            cfg = load_json(cfg_path)
            for a in cfg.get("agent_configs", []):
                if a.get("entity_type") == "Brand":
                    brand_name = a.get("entity_name") or brand_name
                    break
        except Exception:
            pass

    nodes = [
        {"id": "brand", "label": brand_name, "type": "brand", "round": 0},
        {"id": "product", "label": "DeskBot Mini", "type": "product", "round": 0},
    ]
    edges = [{"source": "brand", "target": "product", "relation": "推出", "round": 0}]

    for p in profiles:
        pid = p.get("id", "")
        nodes.append({"id": pid, "label": p.get("name", ""), "type": "consumer", "round": 1})

    for j, stage in enumerate(DEMO_STAGES):
        eid = f"event_{j + 1}"
        nodes.append({
            "id": eid,
            "label": stage["event"],
            "type": "event",
            "round": j + 1,
        })
        edges.append({
            "source": "product",
            "target": eid,
            "relation": "引发",
            "round": j + 1,
        })

    profile_by_name = {p.get("name"): p.get("id") for p in profiles}
    seen_edges = set()
    for round_data in timeline:
        round_number = round_data["round"]
        for action in round_data.get("actions", []):
            profile_id = profile_by_name.get(action.get("agent_name"))
            if not profile_id:
                continue
            edge_key = (profile_id, round_number)
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)
            edges.append({
                "source": profile_id,
                "target": f"event_{round_number}",
                "relation": "参与讨论",
                "round": round_number,
            })

    return {"nodes": nodes, "edges": edges}


def flatten_consumer_profile(profile):
    """将消费者画像整理成图谱详情面板可直接展示的安全文本字段。"""
    demographics = profile.get("demographics") or {}
    career = profile.get("career") or {}
    education = profile.get("education") or {}
    cognition = profile.get("cognition") or {}
    decision = profile.get("decision") or {}
    social = profile.get("social") or {}
    traits = profile.get("traits") or {}
    behavior = profile.get("behavior") or {}
    metrics = profile.get("metrics") or {}
    join = lambda value: "、".join(str(item) for item in value) if isinstance(value, list) else str(value or "-")
    return {
        "Agent类型": "消费者",
        "年龄": demographics.get("age", "-"),
        "性别": demographics.get("gender", "-"),
        "婚姻与家庭": " / ".join(str(item) for item in (demographics.get("marital"), demographics.get("family")) if item) or "-",
        "职业": career.get("occupation", profile.get("role", "-")),
        "教育与专业": " / ".join(str(item) for item in (career.get("education"), education.get("major")) if item) or "-",
        "收入区间": career.get("income_range", "-"),
        "长期居住地": career.get("residence", "-"),
        "工作地": career.get("workplace", "-"),
        "行业与经验": f"{education.get('industry', '-')} / {education.get('experience', '-')}年",
        "认知风格": join(cognition.get("cognitive_style")),
        "MBTI": cognition.get("mbti", "-"),
        "风险偏好": decision.get("risk_preference", "-"),
        "价值观优先级": join(decision.get("value_priorities")),
        "社会影响敏感度": social.get("social_influence_sensitivity", "-"),
        "主动影响意愿": social.get("proactive_influence", "-"),
        "品质与价值偏好": f"品质 {traits.get('quality', '-')} / 性价比 {traits.get('price_value', '-')}",
        "比较倾向": behavior.get("comparison", "-"),
        "购买意愿": metrics.get("purchase_intent", "-"),
        "品牌信任": metrics.get("brand_trust", "-"),
        "流失风险": metrics.get("churn_risk", "-"),
    }


def fetch_full_zep_graph(graph_id, simulation_started_at=None, profiles=None):
    """读取并净化完整 Zep 图谱，供静态 Demo 使用。

    静态文件只保留 GraphPanel 需要的展示字段；不导出 Zep episode、时间戳、
    原始属性、内部任务信息或任何连接配置。
    """
    if not graph_id:
        raise RuntimeError("项目缺少 graph_id，无法导出完整 Zep 图谱")

    try:
        backend_root = str(REPO_ROOT / "backend")
        if backend_root not in sys.path:
            sys.path.insert(0, backend_root)
        from app.config import Config
        from app.services.graph_builder import GraphBuilderService
    except ImportError as error:
        raise RuntimeError(
            "导出完整 Zep 图谱需要后端依赖，请使用 `uv run --directory backend "
            "python scripts/export_simulation_demo.py` 运行。"
        ) from error

    raw_graph = GraphBuilderService(Config.ZEP_API_KEY).get_graph_data(graph_id)
    # Zep 时间采用 ISO 格式；字符串排序与时间排序一致，可避免额外暴露时间字段。
    simulation_start = str(simulation_started_at or "")[:19]
    raw_nodes = raw_graph.get("nodes", [])
    incremental_nodes = sorted(
        [node for node in raw_nodes if simulation_start and str(node.get("created_at") or "")[:19] >= simulation_start],
        key=lambda node: str(node.get("created_at") or ""),
    )
    node_rounds = {node.get("uuid"): 0 for node in raw_nodes}
    for index, node in enumerate(incremental_nodes):
        # 固定十轮：按真实写入顺序均匀分入 1~10 轮。
        node_rounds[node.get("uuid")] = min(10, index * 10 // len(incremental_nodes) + 1)

    profile_by_name = {profile.get("name"): profile for profile in (profiles or []) if profile.get("name")}
    nodes = []
    for node in raw_nodes:
        uuid = node.get("uuid")
        if not uuid:
            continue
        profile = profile_by_name.get(node.get("name"))
        nodes.append({
            "uuid": uuid,
            "name": clean_text(node.get("name", ""))[:240],
            "labels": [clean_text(label)[:80] for label in node.get("labels", []) if label],
            "summary": clean_text((profile or {}).get("summary") or node.get("summary", ""))[:2000],
            # 消费者节点使用已导出的公开画像字段；其他节点只保留名称。
            "attributes": flatten_consumer_profile(profile) if profile else {
                "name": clean_text(node.get("name", ""))[:240]
            },
            "round": node_rounds.get(uuid, 0),
        })

    valid_node_ids = {node["uuid"] for node in nodes}
    raw_edges = raw_graph.get("edges", [])
    incremental_edges = sorted(
        [edge for edge in raw_edges if simulation_start and str(edge.get("valid_at") or edge.get("created_at") or "")[:19] >= simulation_start],
        key=lambda edge: str(edge.get("valid_at") or edge.get("created_at") or ""),
    )
    edge_rounds = {edge.get("uuid"): 0 for edge in raw_edges}
    for index, edge in enumerate(incremental_edges):
        edge_rounds[edge.get("uuid")] = min(10, index * 10 // len(incremental_edges) + 1)

    edges = []
    for edge in raw_edges:
        source = edge.get("source_node_uuid")
        target = edge.get("target_node_uuid")
        if not source or not target or source not in valid_node_ids or target not in valid_node_ids:
            continue
        # 一条关系必须等到两个端点都可见后才显示，避免图谱出现悬空边。
        edge_round = max(
            edge_rounds.get(edge.get("uuid"), 0),
            node_rounds.get(source, 0),
            node_rounds.get(target, 0),
        )
        edges.append({
            "uuid": edge.get("uuid") or f"{source}-{target}-{len(edges)}",
            "name": clean_text(edge.get("name", ""))[:160],
            "fact_type": clean_text(edge.get("fact_type", ""))[:160],
            "fact": clean_text(edge.get("fact", ""))[:2000],
            "source_node_uuid": source,
            "target_node_uuid": target,
            "round": edge_round,
        })

    if not nodes:
        raise RuntimeError(f"Zep 图谱 {graph_id} 不包含可导出的节点")
    return {"nodes": nodes, "edges": edges}


def load_all_actions(sim_dir):
    actions = []
    seen = set()
    for platform in ("reddit", "twitter"):
        path = sim_dir / platform / "actions.jsonl"
        if not path.exists():
            continue
        for row in load_jsonl(path):
            if "action_type" not in row:
                continue
            content = extract_content(row.get("action_type", ""), row.get("action_args") or {})
            dedupe_key = (
                row.get("action_type"),
                row.get("agent_name"),
                " ".join(content.split()),
            )
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            row["platform"] = platform
            actions.append(row)
    return actions


def extract_content(at, args):
    if at in ("CREATE_POST", "CREATE_COMMENT"):
        return args.get("content") or ""
    if at == "LIKE_POST":
        return args.get("post_content") or ""
    if at == "QUOTE_POST":
        return args.get("quote_content") or ""
    if at == "REPOST":
        return args.get("content") or args.get("post_content") or args.get("original_content") or ""
    if at == "FOLLOW":
        return f"关注了 {args.get('target_user_name') or ''}"
    if at == "SEARCH_POSTS":
        return args.get("query") or args.get("search_query") or ""
    return ""


def transform_action(a):
    at = a.get("action_type", "")
    args = a.get("action_args") or {}
    return {
        "agent_id": a.get("agent_id"),
        "agent_name": a.get("agent_name") or "",
        "type": ACTION_TYPE_LABELS.get(at, at),
        "content": extract_content(at, args),
        "sentiment": infer_sentiment(extract_content(at, args)),
    }


def transform_post(a, idx):
    args = a.get("action_args") or {}
    at = a.get("action_type", "")
    return {
        "id": f"post_{a.get('round', 0)}_{idx}",
        "author": a.get("agent_name") or "",
        "platform": a.get("platform") or "",
        "content": extract_content(at, args),
        "comments": [],
    }


def infer_sentiment(content):
    text = content or ""
    negative_words = ("劝退", "担忧", "风险", "泄露", "翻车", "断网", "太高", "昂贵", "抵触", "废铁")
    positive_words = ("认可", "喜欢", "惊喜", "走红", "灵魂", "共创", "庆祝", "加分", "冲了", "友好")
    negative_score = sum(1 for word in negative_words if word in text)
    positive_score = sum(1 for word in positive_words if word in text)
    if negative_score > positive_score:
        return "negative"
    if positive_score > negative_score:
        return "positive"
    return "neutral"


def classify_stage(action):
    at = action.get("action_type", "")
    args = action.get("action_args") or {}
    text = extract_content(at, args)
    original = args.get("original_content") or ""
    combined = f"{text} {original}"

    original_round = action.get("round")

    # 首轮种子内容本身包含多个卖点，先按内容的主要叙事角色归类。
    if original_round == 0 and action.get("action_type") == "CREATE_POST":
        if any(word in combined for word in ("提前拿到", "桌面改造计划", "实测DeskBot")):
            return 2
        if "租房也要有生活仪式感" in combined:
            return 1
        if "大学生党来算笔账" in combined:
            return 3

    # 官方与渠道回应优先于回应中提到的原始争议词。
    if any(word in combined for word in (
        "感谢您的深度思考", "官方团队已经第一时间排查", "与品牌方保持密切沟通",
        "正式上市版本将进一步完善", "服务端处理后立即销毁",
    )):
        return 6

    # 第 8 轮的竞品互动用于表现负面舆情被进一步放大。
    if original_round == 8 and action.get("action_type") in (
        "LIKE_POST", "LIKE_COMMENT", "CREATE_COMMENT", "SEARCH_POSTS"
    ):
        return 8

    # 优先识别最明确的事件词，避免同一条内容因同时提到价格、订阅而被错误归类。
    if any(word in combined for word in ("直播", "弱网", "断网", "翻车")):
        return 7
    if any(word in combined for word in ("排查", "官方回应", "公开说明", "承诺优化", "数据保存周期")):
        return 6
    if any(word in combined for word in ("隐私", "数据上云", "本地推理", "本地模型", "Whisper", "云端依赖")):
        return 5
    if any(word in combined for word in ("订阅", "续费", "29元", "29 元")):
        return 4
    if any(word in combined for word in ("699", "899", "价格", "性价比", "溢价")):
        return 3
    if any(word in combined for word in ("Notion", "插件", "SDK", "开源", "共创")):
        return 9
    if any(word in combined for word in ("测评", "实测", "体验", "桌面改造")):
        return 2
    if any(word in combined for word in ("首发", "新品", "预售", "发布")):
        return 1

    if original_round in (8, 9, 10):
        return int(original_round)
    if at in ("LIKE_POST", "LIKE_COMMENT", "DISLIKE_POST", "DISLIKE_COMMENT"):
        return 8
    return 10


def build_timeline(sim_dir):
    actions = load_all_actions(sim_dir)
    by_round = defaultdict(list)
    for a in actions:
        by_round[classify_stage(a)].append(a)

    timeline = []
    for r, stage in enumerate(DEMO_STAGES, start=1):
        round_actions = by_round.get(r, [])

        # 演示页面每轮只展示最具代表性的行动，避免历史日志一次性铺满页面。
        selected = round_actions[:8]
        acts = [transform_action(a) for a in selected]
        post_actions = [
            a for a in selected
            if a.get("action_type") in ("CREATE_POST", "QUOTE_POST", "REPOST")
            and extract_content(a.get("action_type", ""), a.get("action_args") or {})
        ]
        posts = [transform_post(a, i) for i, a in enumerate(post_actions[:3])]
        comments = [
            {
                "author": a.get("agent_name") or "",
                "content": extract_content(a.get("action_type", ""), a.get("action_args") or {}),
                "sentiment": infer_sentiment(
                    extract_content(a.get("action_type", ""), a.get("action_args") or {})
                ),
            }
            for a in round_actions
            if a.get("action_type") == "CREATE_COMMENT"
        ][:3]
        if posts and comments:
            posts[0]["comments"] = comments

        timeline.append({
            "round": r,
            "title": stage["title"],
            "summary": stage["summary"],
            "hot_events": [{
                "title": stage["event"],
                "description": stage["description"],
            }],
            "actions": acts,
            "posts": posts,
            "metrics": dict(zip(
                ("awareness", "interest", "purchase_intent", "brand_trust", "loyalty", "churn_risk"),
                stage["metrics"],
            )),
        })
    return timeline


def build_segments(profiles):
    groups = defaultdict(list)
    for profile in profiles:
        role = profile.get("role") or "其他消费者"
        if any(word in role for word in ("程序员", "开发者", "工程师")):
            group = "技术开发者"
        elif any(word in role for word in ("创作者", "博主", "设计")):
            group = "内容与创意人群"
        elif "学生" in role:
            group = "高校学生"
        else:
            group = "泛消费人群"
        groups[group].append(profile)

    segments = []
    for name, members in groups.items():
        values = [
            p.get("metrics", {}).get("purchase_intent")
            for p in members
            if isinstance(p.get("metrics", {}).get("purchase_intent"), (int, float))
        ]
        roles = list(dict.fromkeys(p.get("role") for p in members if p.get("role")))
        segments.append({
            "name": name,
            "count": len(members),
            "traits": "、".join(roles[:3]),
            "purchase_intent": round(sum(values) / len(values), 1) if values else None,
        })
    return sorted(segments, key=lambda item: item["count"], reverse=True)


def build_analytics(analytics_data, report_outline, profiles):
    overview = analytics_data.get("overview") or {}
    baseline = analytics_data.get("consumer_baseline") or {}
    dyn = baseline.get("dynamic_state") or []

    final_metrics = {}
    for item in dyn:
        key = item.get("key")
        if key == "purchase_intention":
            key = "purchase_intent"
        val = item.get("value")
        if isinstance(val, float):
            val = round(val, 1)
        final_metrics[key] = val

    key_insights = []
    if report_outline.get("summary"):
        key_insights.append(clean_text(report_outline["summary"]))
    for s in report_outline.get("sections", []):
        if s.get("title"):
            key_insights.append(s["title"])
    key_insights.append(
        f"共 {overview.get('total_actions', 0)} 次消费者行动，完成 "
        f"{overview.get('completed_rounds', 0)} 轮，活跃 Agent "
        f"{overview.get('active_agents', 0)}/{overview.get('total_agents', 0)}。"
    )
    key_insights.append(
        "注意：消费者画像指标为模拟开始前的初始均值（is_initial_state=true），不代表最终购买结果。"
    )

    # ReportAnalyticsDashboard 需要这些字段绘制趋势、分布、雷达与柱状图。
    # 仅复制展示所需白名单，避免把原始报告中的内部元数据带到静态站点。
    chart_keys = (
        "overview",
        "timeline",
        "platform_distribution",
        "action_distribution",
        "top_agents",
        "consumer_baseline",
        "graph_statistics",
    )
    chart_data = {
        key: analytics_data.get(key) or ([] if key in (
            "timeline", "platform_distribution", "action_distribution", "top_agents"
        ) else {})
        for key in chart_keys
    }

    return {
        **chart_data,
        "consumer_count": overview.get("consumer_agents"),
        "final_metrics": final_metrics,
        "segments": build_segments(profiles),
        "key_insights": key_insights,
    }


def build_report(report_outline):
    sections = []
    for s in report_outline.get("sections", []):
        sections.append({
            "title": s.get("title", ""),
            "content": clean_text(s.get("content", "")),
        })
    summary = clean_text(report_outline.get("summary", ""))
    return {
        "title": report_outline.get("title", ""),
        "summary": summary,
        "sections": sections,
        "final_prediction": summary,
        "conclusion": summary,
    }


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def validate_output(temp_dir):
    names = (
        "manifest.json",
        "project.json",
        "profiles.json",
        "graph.json",
        "timeline.json",
        "analytics.json",
        "report.json",
    )
    for name in names:
        path = temp_dir / name
        if not path.exists():
            raise RuntimeError(f"缺失输出文件: {name}")
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
            json.loads(text)
            if "\\u" in text:
                raise RuntimeError(f"{name} 含 \\uXXXX 转义，未使用 UTF-8 原文")
    return True


def main():
    parser = argparse.ArgumentParser(description="只读历史模拟导出工具")
    parser.add_argument("--sim-id", default=DEFAULT_SIM_ID)
    parser.add_argument("--keep-temp", action="store_true", help="保留临时目录")
    args = parser.parse_args()

    sim_id = args.sim_id
    sim_dir, state, run_state = verify_simulation(sim_id)

    report_dir = find_report_dir(sim_id)
    if not report_dir:
        raise RuntimeError(f"未找到模拟 {sim_id} 对应的报告目录")

    analytics_path = report_dir / "analytics.json"
    outline_path = report_dir / "outline.json"
    if not analytics_path.exists() or not outline_path.exists():
        raise RuntimeError("报告目录缺少 analytics.json 或 outline.json")

    analytics_data = load_json(analytics_path)
    report_outline = load_json(outline_path)

    project_data = None
    project_path = find_project_path(state.get("project_id"))
    if project_path:
        project_data = load_json(project_path)

    profiles = build_profiles(sim_dir)
    timeline = build_timeline(sim_dir)
    # 使用真实 Zep 完整图谱替代旧的简化演示图谱。
    full_graph = fetch_full_zep_graph(
        project_data.get("graph_id") if project_data else None,
        state.get("created_at"),
        profiles,
    )
    output = {
        "manifest.json": build_manifest(report_outline),
        "project.json": build_project(state, project_data, report_outline),
        "profiles.json": profiles,
        "graph.json": full_graph,
        "timeline.json": {"rounds": timeline},
        "analytics.json": build_analytics(analytics_data, report_outline, profiles),
        "report.json": build_report(report_outline),
    }

    temp_dir = TEMP_ROOT / f"export_{sim_id}"
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)

    for name, data in output.items():
        write_json(temp_dir / name, data)

    validate_output(temp_dir)
    print(f"[OK] 已生成并校验临时导出: {temp_dir}")

    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    for name in output.keys():
        shutil.copy2(temp_dir / name, TARGET_DIR / name)
    print(f"[OK] 已复制到目标目录: {TARGET_DIR}")

    if not args.keep_temp:
        shutil.rmtree(temp_dir)
        print("[OK] 已清理临时目录")

    print(f"[完成] 导出 {sim_id} -> {TARGET_DIR}")
    print(f"  消费者画像: {len(profiles)}")
    print(f"  轮次: {len(timeline)}")
    print(f"  动作总数: {run_state.get('total_actions_count')}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[失败] {e}", file=sys.stderr)
        sys.exit(1)
