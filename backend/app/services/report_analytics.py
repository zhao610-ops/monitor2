"""报告完成后的确定性统计快照。

该模块只读取已经落盘的模拟、画像与报告文件，不参与模拟运行，也不依赖
Zep 在线状态。统计失败时不会改变原报告状态。
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, List

from ..config import Config
from ..utils.logger import get_logger


logger = get_logger("mirofish.report_analytics")


ACTION_LABELS = {
    "CREATE_POST": "发布内容",
    "CREATE_COMMENT": "发表评论",
    "LIKE_POST": "点赞帖子",
    "DISLIKE_POST": "点踩帖子",
    "LIKE_COMMENT": "点赞评论",
    "DISLIKE_COMMENT": "点踩评论",
    "REPOST": "转发",
    "QUOTE_POST": "引用转发",
    "FOLLOW": "关注",
    "MUTE": "屏蔽",
    "SEARCH_POSTS": "搜索帖子",
    "SEARCH_USER": "搜索用户",
    "TREND": "查看趋势",
    "REFRESH": "刷新",
    "DO_NOTHING": "无动作",
    "INTERVIEW": "采访",
}

CONSUMER_METRIC_LABELS = {
    "awareness": "认知度",
    "interest": "兴趣度",
    "purchase_intention": "购买意愿",
    "brand_trust": "品牌信任",
    "loyalty": "忠诚度",
    "churn_risk": "流失风险",
}

DECISION_METRIC_LABELS = {
    "quality_orientation": "品质导向",
    "price_value_orientation": "性价比导向",
    "brand_orientation": "品牌导向",
    "novelty_orientation": "新颖导向",
    "impulsiveness": "冲动倾向",
    "choice_confusion": "选择困惑",
    "comparison_tendency": "比较倾向",
    "habitual_purchase": "习惯购买",
    "brand_loyalty_tendency": "品牌忠诚倾向",
    "experience_entertainment_orientation": "体验娱乐导向",
}

CONTENT_ACTIONS = {"CREATE_POST", "CREATE_COMMENT"}
NEGATIVE_ACTIONS = {"DISLIKE_POST", "DISLIKE_COMMENT", "MUTE"}
NON_INTERACTION_ACTIONS = CONTENT_ACTIONS | {
    "SEARCH_POSTS",
    "SEARCH_USER",
    "TREND",
    "REFRESH",
    "DO_NOTHING",
    "INTERVIEW",
}


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as stream:
            return json.load(stream)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def _read_jsonl(path: str) -> Iterable[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as stream:
            for line in stream:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    yield item
    except OSError:
        return


def _safe_ratio(numerator: int, denominator: int) -> float:
    return round((numerator / denominator * 100), 1) if denominator else 0.0


def _average_metrics(
    profiles: List[Dict[str, Any]],
    section: str,
    labels: Dict[str, str],
) -> List[Dict[str, Any]]:
    values: Dict[str, List[float]] = defaultdict(list)
    for profile in profiles:
        consumer_profile = profile.get("consumer_profile", {})
        metrics = consumer_profile.get(section, {}) if isinstance(consumer_profile, dict) else {}
        if not isinstance(metrics, dict):
            continue
        for key in labels:
            value = metrics.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[key].append(float(value))

    return [
        {
            "key": key,
            "label": label,
            "value": round(sum(values[key]) / len(values[key]), 1) if values[key] else 0.0,
            "sample_size": len(values[key]),
        }
        for key, label in labels.items()
    ]


class ReportAnalyticsService:
    """生成、读取并导出报告统计快照。"""

    REPORTS_DIR = os.path.join(Config.UPLOAD_FOLDER, "reports")
    SIMULATIONS_DIR = Config.OASIS_SIMULATION_DATA_DIR

    @classmethod
    def _report_dir(cls, report_id: str) -> str:
        return os.path.join(cls.REPORTS_DIR, report_id)

    @classmethod
    def _analytics_path(cls, report_id: str) -> str:
        return os.path.join(cls._report_dir(report_id), "analytics.json")

    @classmethod
    def load(cls, report_id: str) -> Dict[str, Any] | None:
        data = _read_json(cls._analytics_path(report_id), None)
        return data if isinstance(data, dict) else None

    @classmethod
    def ensure(cls, report_id: str, force: bool = False) -> Dict[str, Any]:
        if not force:
            existing = cls.load(report_id)
            if existing:
                return existing
        return cls.generate(report_id)

    @classmethod
    def generate(cls, report_id: str) -> Dict[str, Any]:
        report_dir = cls._report_dir(report_id)
        meta_path = os.path.join(report_dir, "meta.json")
        meta = _read_json(meta_path, None)
        if not isinstance(meta, dict):
            raise ValueError(f"报告不存在或元数据损坏: {report_id}")

        simulation_id = str(meta.get("simulation_id") or "")
        simulation_dir = os.path.join(cls.SIMULATIONS_DIR, simulation_id)
        run_state = _read_json(os.path.join(simulation_dir, "run_state.json"), {})
        config = _read_json(os.path.join(simulation_dir, "simulation_config.json"), {})
        profiles = _read_json(os.path.join(simulation_dir, "consumer_profiles.json"), [])
        if not isinstance(profiles, list):
            profiles = []

        actions: List[Dict[str, Any]] = []
        configured_agents = len(config.get("agent_configs", [])) if isinstance(config, dict) else 0
        logged_agents = 0
        for platform in ("twitter", "reddit"):
            log_path = os.path.join(simulation_dir, platform, "actions.jsonl")
            for item in _read_jsonl(log_path):
                if item.get("event_type") == "simulation_start":
                    logged_agents = max(logged_agents, int(item.get("agents_count") or 0))
                if not item.get("action_type"):
                    continue
                action = dict(item)
                action["platform"] = platform
                action["round_num"] = int(item.get("round_num", item.get("round", 0)) or 0)
                actions.append(action)

        platform_counts = Counter(action["platform"] for action in actions)
        action_counts = Counter(str(action.get("action_type")) for action in actions)
        active_agent_ids = {action.get("agent_id") for action in actions if action.get("agent_id") is not None}

        timeline_map: Dict[int, Dict[str, Any]] = {}
        agent_map: Dict[Any, Dict[str, Any]] = {}
        for action in actions:
            round_num = action["round_num"]
            timeline = timeline_map.setdefault(round_num, {
                "round_num": round_num,
                "twitter_actions": 0,
                "reddit_actions": 0,
                "total_actions": 0,
                "active_agents": set(),
            })
            timeline[f"{action['platform']}_actions"] += 1
            timeline["total_actions"] += 1
            if action.get("agent_id") is not None:
                timeline["active_agents"].add(action.get("agent_id"))

            agent_id = action.get("agent_id")
            agent = agent_map.setdefault(agent_id, {
                "agent_id": agent_id,
                "agent_name": action.get("agent_name") or f"Agent_{agent_id}",
                "total_actions": 0,
                "twitter_actions": 0,
                "reddit_actions": 0,
            })
            agent["total_actions"] += 1
            agent[f"{action['platform']}_actions"] += 1

        current_round = int(run_state.get("current_round") or 0)
        timeline = []
        if timeline_map:
            first_round = 0 if 0 in timeline_map else min(timeline_map)
            last_round = max(current_round, max(timeline_map))
            round_numbers = range(first_round, last_round + 1)
        else:
            round_numbers = []
        for round_num in round_numbers:
            item = timeline_map.get(round_num, {
                "round_num": round_num,
                "twitter_actions": 0,
                "reddit_actions": 0,
                "total_actions": 0,
                "active_agents": set(),
            })
            item["active_agents_count"] = len(item.pop("active_agents"))
            timeline.append(item)

        agent_statistics = sorted(
            agent_map.values(),
            key=lambda item: item["total_actions"],
            reverse=True,
        )

        total_actions = len(actions)
        content_actions = sum(action_counts.get(name, 0) for name in CONTENT_ACTIONS)
        negative_actions = sum(action_counts.get(name, 0) for name in NEGATIVE_ACTIONS)
        interaction_actions = sum(
            count for name, count in action_counts.items()
            if name not in NON_INTERACTION_ACTIONS
        )
        peak = max(timeline, key=lambda item: item["total_actions"], default=None)

        total_rounds = int(run_state.get("total_rounds") or 0)
        minutes_per_round = int(config.get("time_config", {}).get("minutes_per_round") or 0)
        total_agents = configured_agents or logged_agents or len(active_agent_ids)

        markdown = str(meta.get("markdown_content") or "")
        report_sections = len(meta.get("outline", {}).get("sections", []))
        quote_count = len(re.findall(r"^>\s+", markdown, flags=re.MULTILINE))
        graph_statistics, evidence_statistics = cls._read_report_evidence(report_dir)

        analytics = {
            "version": 1,
            "report_id": report_id,
            "simulation_id": simulation_id,
            "graph_id": meta.get("graph_id"),
            "generated_at": datetime.now().isoformat(),
            "overview": {
                "runner_status": run_state.get("runner_status", "unknown"),
                "completed_rounds": current_round,
                "configured_rounds": total_rounds,
                "minutes_per_round": minutes_per_round,
                "simulated_duration_minutes": current_round * minutes_per_round,
                "total_agents": total_agents,
                "consumer_agents": len(profiles),
                "active_agents": len(active_agent_ids),
                "active_agent_rate": _safe_ratio(len(active_agent_ids), total_agents),
                "total_actions": total_actions,
                "twitter_actions": platform_counts.get("twitter", 0),
                "reddit_actions": platform_counts.get("reddit", 0),
                "content_actions": content_actions,
                "interaction_actions": interaction_actions,
                "negative_actions": negative_actions,
                "content_action_rate": _safe_ratio(content_actions, total_actions),
                "interaction_action_rate": _safe_ratio(interaction_actions, total_actions),
                "negative_action_rate": _safe_ratio(negative_actions, total_actions),
                "peak_round": peak["round_num"] if peak else None,
                "peak_round_actions": peak["total_actions"] if peak else 0,
                "report_sections": report_sections,
                "source_quotes": quote_count,
                "report_created_at": meta.get("created_at"),
                "report_completed_at": meta.get("completed_at"),
            },
            "platform_distribution": [
                {"key": "twitter", "label": "Plaza", "value": platform_counts.get("twitter", 0)},
                {"key": "reddit", "label": "Community", "value": platform_counts.get("reddit", 0)},
            ],
            "timeline": timeline,
            "action_distribution": [
                {
                    "key": name,
                    "label": ACTION_LABELS.get(name, name),
                    "value": count,
                }
                for name, count in action_counts.most_common()
            ],
            "top_agents": agent_statistics[:10],
            "agent_statistics": agent_statistics,
            "consumer_baseline": {
                "dynamic_state": _average_metrics(
                    profiles, "dynamic_state", CONSUMER_METRIC_LABELS
                ),
                "consumption_decision": _average_metrics(
                    profiles, "consumption_decision", DECISION_METRIC_LABELS
                ),
                "sample_size": len(profiles),
                "is_initial_state": True,
            },
            "graph_statistics": graph_statistics,
            "evidence_statistics": {
                **evidence_statistics,
                "source_quotes": quote_count,
            },
            "data_quality": {
                "simulation_data_available": os.path.isdir(simulation_dir),
                "actions_available": bool(actions),
                "consumer_profiles_available": bool(profiles),
                "consumer_metrics_are_initial_state": True,
                "notes": [
                    "动作、轮次和活跃度均来自落盘日志。",
                    "消费者画像指标为模拟开始前的初始均值，不代表最终购买结果。",
                ],
            },
        }

        os.makedirs(report_dir, exist_ok=True)
        target = cls._analytics_path(report_id)
        temp_path = f"{target}.tmp"
        with open(temp_path, "w", encoding="utf-8") as stream:
            json.dump(analytics, stream, ensure_ascii=False, indent=2)
        os.replace(temp_path, target)
        logger.info("报告统计快照已生成: report_id=%s", report_id)
        return analytics

    @classmethod
    def _read_report_evidence(cls, report_dir: str) -> tuple[Dict[str, Any], Dict[str, Any]]:
        tool_calls = 0
        tool_results = 0
        tool_failures = 0
        facts = 0
        entities = 0
        relationships = 0

        for item in _read_jsonl(os.path.join(report_dir, "agent_log.jsonl")):
            action = item.get("action")
            details = item.get("details", {})
            if action == "tool_call":
                tool_calls += 1
            elif action == "tool_result":
                tool_results += 1
                result = str(details.get("result") or "")
                if "工具执行失败" in result or "调用失败" in result:
                    tool_failures += 1
                facts = max(facts, *[int(v) for v in re.findall(r"相关预测事实:\s*(\d+)条", result)] or [0])
                entities = max(entities, *[int(v) for v in re.findall(r"涉及实体:\s*(\d+)个", result)] or [0])
                relationships = max(relationships, *[int(v) for v in re.findall(r"关系链:\s*(\d+)条", result)] or [0])

        nodes = 0
        edges = 0
        console_path = os.path.join(report_dir, "console_log.txt")
        try:
            with open(console_path, "r", encoding="utf-8") as stream:
                console_text = stream.read()
            node_values = [int(v) for v in re.findall(r"获取到\s*(\d+)\s*个节点", console_text)]
            edge_values = [int(v) for v in re.findall(r"获取到\s*(\d+)\s*条边", console_text)]
            nodes = max(node_values, default=0)
            edges = max(edge_values, default=0)
        except OSError:
            pass

        return (
            {
                "nodes": nodes,
                "edges": edges,
                "retrieved_entities": entities,
                "retrieved_relationships": relationships,
            },
            {
                "tool_calls": tool_calls,
                "tool_results": tool_results,
                "tool_failures": tool_failures,
                "max_retrieved_facts": facts,
            },
        )

    @classmethod
    def build_json_export(cls, report_id: str) -> bytes:
        meta = _read_json(os.path.join(cls._report_dir(report_id), "meta.json"), {})
        payload = {
            "report": meta,
            "analytics": cls.ensure(report_id),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")

    @classmethod
    def build_csv_zip(cls, report_id: str) -> bytes:
        analytics = cls.ensure(report_id)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            cls._write_csv(archive, "overview.csv", [analytics["overview"]])
            cls._write_csv(archive, "timeline.csv", analytics["timeline"])
            cls._write_csv(archive, "action_distribution.csv", analytics["action_distribution"])
            cls._write_csv(archive, "top_agents.csv", analytics["top_agents"])
            cls._write_csv(archive, "all_agents.csv", analytics.get("agent_statistics", []))
            cls._write_csv(
                archive,
                "consumer_dynamic_state.csv",
                analytics["consumer_baseline"]["dynamic_state"],
            )
            cls._write_csv(
                archive,
                "consumer_decision.csv",
                analytics["consumer_baseline"]["consumption_decision"],
            )
            cls._write_csv(archive, "graph_statistics.csv", [analytics["graph_statistics"]])
            cls._write_csv(archive, "evidence_statistics.csv", [analytics["evidence_statistics"]])
        return buffer.getvalue()

    @staticmethod
    def _write_csv(archive: zipfile.ZipFile, filename: str, rows: List[Dict[str, Any]]) -> None:
        text = io.StringIO(newline="")
        if rows:
            fieldnames = list(rows[0].keys())
            writer = csv.DictWriter(text, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        archive.writestr(filename, "\ufeff" + text.getvalue())
