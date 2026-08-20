"""消费者市场模拟中的参与型实体筛选与虚拟消费者构建。"""

import re
import uuid
from typing import Iterable, List

from .zep_entity_reader import EntityNode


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
) -> List[EntityNode]:
    """构建指定数量的虚拟消费者实体，并保持ID在同一模拟中稳定。"""

    consumers: List[EntityNode] = []
    for index in range(count):
        display_index = index + 1
        consumer_uuid = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"mirofish:{simulation_id}:consumer:{display_index}")
        )
        consumers.append(
            EntityNode(
                uuid=consumer_uuid,
                name=f"消费者{display_index:03d}",
                labels=["Entity", "Consumer"],
                summary=(
                    f"消费者市场模拟中的第{display_index}位虚拟消费者。"
                    f"必须满足画像硬约束：{profile_requirement}。"
                    f"本次市场预测目标：{simulation_requirement}。"
                    "在满足硬约束的前提下，应与其他消费者在职业、收入、家庭、认知、人格、"
                    "风险偏好、消费决策与初始动态状态上形成真实差异。"
                ),
                attributes={
                    "synthetic_consumer": True,
                    "agent_role": "consumer",
                    "consumer_index": display_index,
                    "consumer_total": count,
                    "consumer_profile_requirement": profile_requirement,
                    "simulation_requirement": simulation_requirement,
                },
            )
        )
    return consumers

