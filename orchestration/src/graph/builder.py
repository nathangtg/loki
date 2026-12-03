from __future__ import annotations

from typing import Literal

from langgraph.graph import StateGraph, START, END

from src.graph import telemetry
from src.graph.config import LokiState
from src.graph.nodes import (
    plan_node,
    skill_node,
    route_node,
    observe_node,
    reason_node,
    act_node,
    reflect_node,
    finish_node,
)

_COMPILED_GRAPH = None


def _after_plan(state: LokiState) -> Literal["skill", "finish"]:
    if state.get("done"):
        return "finish"
    return "skill"


def _after_skill(state: LokiState) -> Literal["route", "finish"]:
    if state.get("done"):
        return "finish"
    return "route"


def _after_route(state: LokiState) -> Literal["route", "observe", "finish"]:
    if state.get("done"):
        return "finish"
    if state.get("step_routed"):
        return "route"
    return "observe"


def _after_reason(state: LokiState) -> Literal["act", "finish"]:
    if state.get("done"):
        return "finish"
    return "act"


def _after_reflect(state: LokiState) -> Literal["route", "finish"]:
    if state.get("done"):
        return "finish"
    if state.get("error"):
        return "finish"
    return "route"


def build_loki_graph():
    global _COMPILED_GRAPH
    if _COMPILED_GRAPH is not None:
        return _COMPILED_GRAPH

    g = StateGraph(LokiState)

    g.add_node("plan", telemetry.timed_node("plan", plan_node))
    g.add_node("skill", telemetry.timed_node("skill", skill_node))
    g.add_node("route", telemetry.timed_node("route", route_node))
    g.add_node("observe", telemetry.timed_node("observe", observe_node))
    g.add_node("reason", telemetry.timed_node("reason", reason_node))
    g.add_node("act", telemetry.timed_node("act", act_node))
    g.add_node("reflect", telemetry.timed_node("reflect", reflect_node))
    g.add_node("finish", telemetry.timed_node("finish", finish_node))

    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", _after_plan)
    g.add_conditional_edges("skill", _after_skill)
    g.add_conditional_edges("route", _after_route)
    g.add_edge("observe", "reason")
    g.add_conditional_edges("reason", _after_reason)
    g.add_edge("act", "reflect")
    g.add_conditional_edges("reflect", _after_reflect)
    g.add_edge("finish", END)

    _COMPILED_GRAPH = g.compile()
    return _COMPILED_GRAPH
