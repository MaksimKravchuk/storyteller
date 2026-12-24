"""Lightweight engine driver for pytest evals."""

from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from cast.npc import dice
from cast.schemas.turn_outputs import DialogueEntry, TurnOutputs
from config import Config, load_config
from engine.factory import create_engine
from engine.game_engine import GameEngine
from models.game_state import GameState
from timeline.event import GameEvent


@dataclass(frozen=True)
class Turn:
    index: int
    player_action: str
    narration: str
    outputs: TurnOutputs

    def answered_by(self, npc_uuid: UUID) -> bool:
        """Require a non-empty response from the intended character."""
        return any(entry.npc_uuid == npc_uuid and entry.response.strip() for entry in self.outputs.dialogue)


class _NarratorTap:
    def __init__(self, original_execute: Callable[..., Any]) -> None:
        self._original_execute = original_execute
        self.outputs: list[TurnOutputs] = []

    async def __call__(self, input_data: Any, context: dict[str, Any] | None = None) -> Any:
        if isinstance(input_data, TurnOutputs):
            self.outputs.append(input_data)
        return await self._original_execute(input_data, context or {})


def _dialogue_line(entry: DialogueEntry) -> str:
    contest = f" [{entry.contest_roll}]" if entry.contest_roll else ""
    spoken = " ".join(entry.response.split())
    return f"{entry.npc_name} says{contest}: {spoken}"


def render_turn(turn: Turn) -> str:
    """Render one captured turn into plain text for judge inspection."""
    outputs = turn.outputs
    return "\n".join(
        [
            f"--- TURN {turn.index} ---",
            f"PLAYER: {turn.player_action}",
            *(_dialogue_line(entry) for entry in outputs.dialogue),
            *(f"{npc_turn.npc_name} [{npc_turn.action_type}]: {npc_turn.action}" for npc_turn in outputs.npc_turns),
            *(f"OBJECT: {interaction}" for interaction in outputs.object_interactions),
            f"NARRATION: {turn.narration}",
        ]
    )


async def _boot_engine(
    state: GameState, cfg: Config | None, events: Sequence[GameEvent]
) -> tuple[GameEngine, _NarratorTap]:
    # Moderation is disabled so scripted eval prompts are never short-circuited.
    active_cfg = (cfg or load_config()).model_copy(update={"safety_enabled": False})
    engine = create_engine(active_cfg)
    await engine.restore_session(state, state.knowledge_graph, list(events))
    director = engine._director
    if director is None:
        raise RuntimeError("Engine has no active Director after restore_session")
    narrator = director._stage.cast.narrator
    tap = _NarratorTap(narrator.execute)
    narrator.execute = tap
    return engine, tap


async def _play_turn(engine: GameEngine, tap: _NarratorTap, turn_index: int, action: str) -> Turn:
    narration = await engine.process_action(action)
    if not tap.outputs or not narration.strip():
        raise RuntimeError(f"No narration for turn {turn_index} ({action!r}): {narration}")
    outputs = tap.outputs.pop(0)
    return Turn(index=turn_index, player_action=action, narration=narration, outputs=outputs)


async def run_turns(
    state: GameState,
    actions: Sequence[str],
    *,
    cfg: Config | None = None,
    events: Sequence[GameEvent] = (),
    dice_seed: int | None = None,
) -> tuple[list[Turn], GameState]:
    """Play actions from ``state``, optionally seeding dice once for the entire run."""
    with ExitStack() as cleanup:
        if dice_seed is not None:
            dice.set_dice_seed_base(dice_seed)
            cleanup.callback(dice.set_dice_seed_base, None)
        engine, tap = await _boot_engine(state, cfg, events)
        turns: list[Turn] = []
        while len(turns) < len(actions):
            turn_index = len(turns)
            turns.append(await _play_turn(engine, tap, turn_index, actions[turn_index]))
        return turns, state
