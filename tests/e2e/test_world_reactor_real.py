"""Real-model WorldReactor smoke tests.

The World Reactor resolves a physical INTERACT against a scene object. We
assert the call parses into the typed :class:`WorldEffect` and that a
clearly destructive action yields narration plus a lasting ``delta``.
"""

from __future__ import annotations

import allure
import pytest

from cast.performers.world_reactor import WorldReactor
from cast.schemas.world_effect import WorldEffect
from tests import director_helpers
from tests.e2e._real_llm import real_llm_for

pytestmark = pytest.mark.live


@allure.epic("AI Agent Orchestration")
@allure.feature("WorldReactor real-model physical outcomes")
class TestWorldReactorRealModel:
    @allure.story("Destructive interaction persists")
    @allure.title("A real World Reactor returns narration and a lasting delta when the player smashes a window")
    @pytest.mark.asyncio
    async def test_real_model_smash_returns_delta(self):
        game_state = director_helpers.make_game_state()
        reactor = WorldReactor(llm_client=real_llm_for("world_reactor"), language="English")

        effect = await reactor.act(
            "window",
            {"game_state": game_state, "player_action": "I smash the window with a heavy stone."},
        )

        assert isinstance(effect, WorldEffect)
        assert effect.narration.strip()
        assert effect.delta.strip(), "smashing a window must leave a lasting change"
        assert all(event.hours_from_now >= 0 for event in effect.delayed_events)
