from types import SimpleNamespace

from app.services.report_agent import ReportAgent


class DummyLLM:
    pass


class DummyZepTools:
    def __init__(self):
        self.quick_search_calls = []

    def quick_search(self, **kwargs):
        self.quick_search_calls.append(kwargs)
        return SimpleNamespace(to_text=lambda: "搜索成功")


def make_agent(monkeypatch, *, interview_available=False, simulation_requirement="模拟需求"):
    monkeypatch.setattr(
        ReportAgent,
        "_is_interview_available",
        lambda _self: interview_available,
    )
    zep_tools = DummyZepTools()
    agent = ReportAgent(
        graph_id="graph-1",
        simulation_id="sim-1",
        simulation_requirement=simulation_requirement,
        llm_client=DummyLLM(),
        zep_tools=zep_tools,
    )
    return agent, zep_tools


def test_closed_environment_removes_interview_tool_everywhere(monkeypatch):
    agent, _zep_tools = make_agent(monkeypatch, interview_available=False)

    assert "interview_agents" not in agent.tools
    assert "interview_agents" not in agent._get_tools_description()
    assert agent._parse_tool_calls(
        '<tool_call>{"name":"interview_agents","parameters":{}}</tool_call>'
    ) == []


def test_alive_environment_keeps_interview_tool(monkeypatch):
    agent, _zep_tools = make_agent(monkeypatch, interview_available=True)

    assert "interview_agents" in agent.tools
    assert agent._parse_tool_calls(
        '<tool_call>{"name":"interview_agents","parameters":{}}</tool_call>'
    ) == [{"name": "interview_agents", "parameters": {}}]


def test_quick_search_uses_report_context_when_query_is_empty(monkeypatch):
    agent, zep_tools = make_agent(monkeypatch)

    result = agent._execute_tool(
        "quick_search",
        {},
        report_context="章节标题：消费者决策路径",
    )

    assert result == "搜索成功"
    assert zep_tools.quick_search_calls == [{
        "graph_id": "graph-1",
        "query": "章节标题：消费者决策路径",
        "limit": 10,
    }]


def test_quick_search_falls_back_to_simulation_requirement(monkeypatch):
    agent, zep_tools = make_agent(
        monkeypatch,
        simulation_requirement="分析产品购买意愿",
    )

    agent._execute_tool("quick_search", {"query": "   "})

    assert zep_tools.quick_search_calls[0]["query"] == "分析产品购买意愿"
