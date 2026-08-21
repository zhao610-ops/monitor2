"""消费者市场模拟中的参与型实体筛选与虚拟消费者构建。"""

import re
import uuid
from typing import Iterable, List

from .zep_entity_reader import EntityNode
from ..utils.locale import get_locale


CONSUMER_ENTITY_TYPES = {
    "consumer",
    "customer",
    "shopper",
    "buyer",
    "user",
    "audience",
}

MARKET_ACTOR_ENTITY_TYPES = {
    "brand",
    "company",
    "competitor",
    "retailer",
    "channel",
    "distributor",
    "dealer",
    "ecommerceplatform",
    "kol",
    "influencer",
    "media",
    "mediaoutlet",
    "expert",
    "regulator",
    "governmentagency",
    "industryassociation",
    "marketingagency",
    "salesperson",
    "executive",
    "organization",
    "person",
}

MAX_AUTOMATIC_MARKET_ROLES = 30


def consumer_sampling_role(index: int, total: int) -> str:
    """按总体比例为AI分配抽样角色，避免消费者画像集中在单一人群。"""

    position = (index - 1) / max(total, 1)
    if position < 0.55:
        return "core_target"
    if position < 0.75:
        return "potential_target"
    if position < 0.90:
        return "price_sensitive"
    return "cautious_skeptic"


def normalize_entity_type(entity_type: str) -> str:
    """统一实体类型写法，便于兼容 PascalCase、下划线与短横线。"""

    return re.sub(r"[^a-z0-9]", "", (entity_type or "").lower())


def select_market_role_entities(entities: Iterable[EntityNode]) -> List[EntityNode]:
    """保留能够参与市场互动的非消费者角色，排除产品、价格等认知对象。"""

    selected: List[EntityNode] = []
    seen_uuids = set()
    for entity in entities:
        entity_type = normalize_entity_type(entity.get_entity_type() or "")
        if entity_type in CONSUMER_ENTITY_TYPES:
            # 消费者统一由用户指定数量生成，避免图谱消费者导致数量超额。
            continue
        if entity_type not in MARKET_ACTOR_ENTITY_TYPES:
            continue
        if entity.uuid in seen_uuids:
            continue
        selected.append(entity)
        seen_uuids.add(entity.uuid)
        if len(selected) >= MAX_AUTOMATIC_MARKET_ROLES:
            break
    return selected


def build_synthetic_consumers(
    simulation_id: str,
    count: int,
    profile_requirement: str,
    simulation_requirement: str,
    market_context: str = "",
) -> List[EntityNode]:
    """构建指定数量的虚拟消费者实体，并保持ID在同一模拟中稳定。"""

    consumers: List[EntityNode] = []
    automatic_profile = not profile_requirement.strip()
    is_chinese = get_locale() == "zh"
    for index in range(count):
        display_index = index + 1
        sampling_role = consumer_sampling_role(display_index, count)
        consumer_uuid = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"mirofish:{simulation_id}:consumer:{display_index}")
        )
        if automatic_profile:
            summary = (
                f"消费者市场模拟中的第{display_index}位AI自动抽样消费者。"
                f"本次市场预测目标：{simulation_requirement}。"
                "AI必须结合市场资料，自主选择与预测最相关的真实消费者身份，"
                "并按照抽样角色形成核心、潜力、价格敏感或谨慎观望人群的合理差异。"
                if is_chinese else
                f"AI-selected consumer {display_index} for a consumer market simulation. "
                f"Forecast goal: {simulation_requirement}. "
                "Use the market context to choose a realistic consumer identity relevant to the forecast, "
                "with balanced coverage of core, potential, price-sensitive, and cautious segments."
            )
            consumer_name = f"消费者{display_index:03d}" if is_chinese else f"Consumer {display_index:03d}"
        else:
            summary = (
                f"消费者市场模拟中的第{display_index}位虚拟消费者。"
                f"必须满足画像硬约束：{profile_requirement}。"
                f"本次市场预测目标：{simulation_requirement}。"
                "在满足硬约束的前提下，应与其他消费者在职业、收入、家庭、认知、人格、"
                "风险偏好、消费决策与初始动态状态上形成真实差异。"
            )
            consumer_name = f"消费者{display_index:03d}"

        consumers.append(
            EntityNode(
                uuid=consumer_uuid,
                name=consumer_name,
                labels=["Entity", "Consumer"],
                summary=summary,
                attributes={
                    "synthetic_consumer": True,
                    "agent_role": "consumer",
                    "consumer_profile_mode": "auto" if automatic_profile else "manual",
                    "consumer_sampling_role": sampling_role,
                    "consumer_index": display_index,
                    "consumer_total": count,
                    "consumer_profile_requirement": profile_requirement,
                    "consumer_market_context": market_context[:4000],
                    "simulation_requirement": simulation_requirement,
                },
            )
        )
    return consumers
