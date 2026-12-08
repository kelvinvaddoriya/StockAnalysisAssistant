"""
Desk graph wiring.

    START → supervisor → ┌─ fundamentals ─┐
                         ├─ news ─────────┤→ synthesizer → END
                         └─ market ───────┘
                         └─ (empty route) ─→ synthesizer

The supervisor's conditional edge fans out to exactly the chosen specialists
(in parallel); they converge on the synthesizer, which waits for whichever
branches were triggered. An empty route skips the desk and goes straight to the
synthesizer (the fast-path / no-data case).

Production usage is just `build_desk_graph(checkpointer)`; each node lazily
builds its model/agent once per compiled graph and reuses it across turns.
The `router` / `agents` / `synth_model` hooks exist so the graph can be driven
entirely offline in tests with fakes injected — no network.
"""
import threading

from langgraph.graph import END, START, StateGraph

from . import models as _models_mod
from . import specialists as _specialists_mod
from . import supervisor as _supervisor_mod
from .specialists import fundamentals_node, market_node, news_node
from .state import SPECIALISTS, SUPERVISOR, SYNTHESIZER, DeskState
from .supervisor import route_after_supervisor, supervisor_node
from .synthesizer import synthesizer_node


def build_desk_graph(checkpointer=None, *, router=None, agents=None, synth_model=None):
    """Compile the analyst-desk graph.

    Args:
        checkpointer: LangGraph checkpointer for per-thread memory (`PostgresSaver`
            in production when `DATABASE_URL` is set, `InMemorySaver` locally).
        router: injected supervisor router (test hook; None ⇒ build once & reuse).
        agents: dict of {specialist_name: agent} test hooks (None ⇒ build once & reuse).
        synth_model: injected synthesizer model (test hook; None ⇒ build once & reuse).
    """
    agents = agents or {}
    cache_lock = threading.Lock()
    cached: dict = {}

    def _get(key, factory):
        with cache_lock:
            if key not in cached:
                cached[key] = factory()
            return cached[key]

    # Thin closures bind the optional test hooks (or cached defaults) while
    # keeping a clean single-arg signature for LangGraph.
    def _supervisor(state):
        active = router or _get('router', _supervisor_mod.make_supervisor)
        return supervisor_node(state, router=active)

    def _fundamentals(state):
        active = agents.get('fundamentals') or _get('fundamentals', _specialists_mod.make_fundamentals_agent)
        return fundamentals_node(state, agent=active)

    def _news(state):
        active = agents.get('news') or _get('news', _specialists_mod.make_news_agent)
        return news_node(state, agent=active)

    def _market(state):
        active = agents.get('market') or _get('market', _specialists_mod.make_market_agent)
        return market_node(state, agent=active)

    def _synthesizer(state):
        active = synth_model or _get('synth_model', _models_mod.make_synthesizer_model)
        return synthesizer_node(state, model=active)

    specialist_nodes = {
        'fundamentals': _fundamentals,
        'news': _news,
        'market': _market,
    }

    g = StateGraph(DeskState)
    g.add_node(SUPERVISOR, _supervisor)
    for name in SPECIALISTS:
        g.add_node(name, specialist_nodes[name])
    g.add_node(SYNTHESIZER, _synthesizer)

    g.add_edge(START, SUPERVISOR)
    # Conditional fan-out: route_after_supervisor returns the list of next nodes.
    g.add_conditional_edges(SUPERVISOR, route_after_supervisor, [*SPECIALISTS, SYNTHESIZER])
    # Fan-in: every specialist converges on the synthesizer.
    for name in SPECIALISTS:
        g.add_edge(name, SYNTHESIZER)
    g.add_edge(SYNTHESIZER, END)

    return g.compile(checkpointer=checkpointer)
