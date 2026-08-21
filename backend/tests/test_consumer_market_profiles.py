import json

from app.services.market_agents import (
    build_synthetic_consumers,
    select_market_role_entities,
)
from app.services.oasis_profile_generator import OasisAgentProfile, OasisProfileGenerator
from app.services.zep_entity_reader import EntityNode


def _entity(uuid: str, name: str, entity_type: str) -> EntityNode:
    return EntityNode(
        uuid=uuid,
        name=name,
        labels=["Entity", entity_type],
        summary=name,
        attributes={},
    )


def test_market_role_filter_excludes_consumers_and_non_actor_objects():
    entities = [
        _entity("consumer", "既有消费者", "Consumer"),
        _entity("product", "测试产品", "Product"),
        _entity("brand", "测试品牌", "Brand"),
        _entity("kol", "测评博主", "KOL"),
    ]

    selected = select_market_role_entities(entities)

    assert [entity.uuid for entity in selected] == ["brand", "kol"]


def test_synthetic_consumer_count_and_identity_are_stable():
    consumers = build_synthetic_consumers(
        simulation_id="sim_test",
        count=5,
        profile_requirement="25到35岁，关注品质",
        simulation_requirement="预测新品购买意愿",
    )
    repeated = build_synthetic_consumers(
        simulation_id="sim_test",
        count=5,
        profile_requirement="25到35岁，关注品质",
        simulation_requirement="预测新品购买意愿",
    )

    assert len(consumers) == 5
    assert len({consumer.uuid for consumer in consumers}) == 5
    assert [consumer.uuid for consumer in consumers] == [consumer.uuid for consumer in repeated]
    assert all(consumer.get_entity_type() == "Consumer" for consumer in consumers)
    assert all(consumer.attributes["synthetic_consumer"] for consumer in consumers)


def test_automatic_consumer_profiles_cover_representative_segments():
    consumers = build_synthetic_consumers(
        simulation_id="sim_auto",
        count=10,
        profile_requirement="",
        simulation_requirement="预测新品购买意愿",
        market_context="面向年轻城市消费者的桌面智能硬件",
    )

    roles = [consumer.attributes["consumer_sampling_role"] for consumer in consumers]
    assert roles.count("core_target") == 6
    assert roles.count("potential_target") == 2
    assert roles.count("price_sensitive") == 1
    assert roles.count("cautious_skeptic") == 1
    assert all(
        consumer.attributes["consumer_profile_mode"] == "auto"
        for consumer in consumers
    )
    assert all(
        consumer.attributes["consumer_market_context"]
        == "面向年轻城市消费者的桌面智能硬件"
        for consumer in consumers
    )


def test_automatic_consumer_prompt_uses_market_context_and_sampling_role():
    generator = OasisProfileGenerator.__new__(OasisProfileGenerator)

    prompt = generator._build_consumer_persona_prompt(
        entity_name="消费者001",
        entity_summary="AI自动抽样消费者",
        entity_attributes={
            "consumer_profile_mode": "auto",
            "consumer_sampling_role": "price_sensitive",
            "consumer_market_context": "产品主打开放生态，价格处于中高端",
            "simulation_requirement": "预测购买意愿和合理价格带",
            "consumer_index": 1,
            "consumer_total": 10,
        },
    )

    assert "AI自动选择" in prompt
    assert "价格敏感消费者" in prompt
    assert "产品主打开放生态" in prompt


def test_rule_based_consumer_profile_contains_all_required_groups():
    generator = OasisProfileGenerator.__new__(OasisProfileGenerator)
    result = generator._generate_profile_rule_based(
        entity_name="消费者001",
        entity_type="Consumer",
        entity_summary="目标消费者",
        entity_attributes={"consumer_profile_requirement": "新一线城市目标消费者"},
    )

    profile = result["consumer_profile"]
    assert set(profile) == {
        "basic_identity",
        "cognitive_personality",
        "psychological_preferences",
        "consumption_decision",
        "dynamic_state",
    }
    assert set(profile["dynamic_state"]) == {
        "awareness",
        "interest",
        "purchase_intention",
        "brand_trust",
        "loyalty",
        "churn_risk",
    }
    assert all(0 <= value <= 100 for value in profile["dynamic_state"].values())


def test_consumer_details_are_saved_outside_oasis_contract(tmp_path):
    generator = OasisProfileGenerator.__new__(OasisProfileGenerator)
    output = tmp_path / "consumer_profiles.json"
    profiles = [
        OasisAgentProfile(
            user_id=0,
            user_name="consumer_001",
            name="消费者001",
            bio="目标消费者",
            persona="完整消费者人设",
            agent_role="consumer",
            consumer_profile={"dynamic_state": {"purchase_intention": 60}},
        ),
        OasisAgentProfile(
            user_id=1,
            user_name="brand_001",
            name="品牌方",
            bio="品牌账号",
            persona="品牌方人设",
            agent_role="market_role",
        ),
    ]

    generator.save_consumer_profiles(profiles, str(output))
    saved = json.loads(output.read_text(encoding="utf-8"))

    assert len(saved) == 1
    assert saved[0]["agent_id"] == 0
    assert saved[0]["consumer_profile"]["dynamic_state"]["purchase_intention"] == 60
