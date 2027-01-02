"""How the nodes connect. The diagram is in docs/approach.md."""

from langgraph.graph import END, START, StateGraph

from src.improved import nodes
from src.improved.models import ImprovedState
from src.mac_sql_langgraph import nodes as baseline
from src.mac_sql_langgraph.graph import after_run_sql

MAX_REVIEW_FIXES = 2


def build_full(selector=baseline.selector):
    """Version D: MAC-SQL with a Python Tester and a Reviewer."""
    return _build(nodes.reviewer, after_checks, selector)


def build_tester_only(selector=baseline.selector):
    """Version C: the SQL is revised whenever the Python disagrees. Nobody judges which is right."""
    return _build(nodes.trust_python, after_checks_tester_only, selector)


def _build(judge, route_after_checks, selector):
    graph = StateGraph(ImprovedState)
    graph.add_node("selector", selector)
    graph.add_node("decomposer", baseline.decomposer)
    graph.add_node("run_sql", baseline.run_sql)
    graph.add_node("refiner", nodes.refiner)
    graph.add_node("tester", nodes.tester)
    # Deferred: waits for the Tester and for the SQL to finish its fixes.
    graph.add_node("checks", nodes.checks, defer=True)
    graph.add_node("reviewer", judge)

    graph.add_edge(START, "selector")
    graph.add_edge("selector", "decomposer")
    graph.add_edge("selector", "tester")
    graph.add_edge("decomposer", "run_sql")
    graph.add_conditional_edges("run_sql", after_run_sql, {"fix": "refiner", "done": "checks"})
    graph.add_edge("refiner", "run_sql")
    graph.add_edge("tester", "checks")
    graph.add_conditional_edges("checks", route_after_checks, {"review": "reviewer", "accept": END})
    graph.add_conditional_edges("reviewer", after_review, {"fix": "refiner", "accept": END})
    return graph.compile()


def after_checks(state: ImprovedState) -> str:
    suspicious = state["results_match"] is False or state["warnings"]
    can_fix = state["review_fixes"] < MAX_REVIEW_FIXES
    return "review" if suspicious and can_fix else "accept"


def after_checks_tester_only(state: ImprovedState) -> str:
    can_fix = state["review_fixes"] < MAX_REVIEW_FIXES
    return "review" if state["results_match"] is False and can_fix else "accept"


def after_review(state: ImprovedState) -> str:
    return "fix" if state["fix_request"] else "accept"
