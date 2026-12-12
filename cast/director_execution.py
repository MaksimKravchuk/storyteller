"""Plan execution helpers for Director."""

from __future__ import annotations

import asyncio
from typing import Any, Callable
from uuid import UUID

from cast import (
    npc_goal_resolution as chronicler_goals,
    npc_goals as tactical_mod,
    director_events,
    director_object_interaction as doi_mod,
    director_retaliation,
    director_witness,
    hostility,
    npc_ticker as npc_ticker_mod,
)
from cast import _reliability_metrics as reliability_metrics, npc_common, npc_social_events, scene_log, scene_place
from cast.director_context import SCENE_CHANGING_ACTIONS, TURN_COUNTING_ACTIONS
from cast.schemas import (
    chronicler_response as chronicler_schema,
    plan_access,
    turn_outputs,
)
from loguru import logger
from models import game_state as game_state_mod, world_state as world_state_mod
from timeline import event as event_mod, event_manager as event_manager_mod, time_costs

GameState = game_state_mod.GameState

GameEvent = event_mod.GameEvent
EventManager = event_manager_mod.EventManager

_KEY_PLAYER_ACTION = "player_action"
_KEY_GAME_STATE = "game_state"


_WAIT_EVENT_LOOKAHEAD_HOURS = 4.0
# Cap on ``PlayerState.player_event_log`` length. Older entries are
# trimmed off the front so the Character sidebar stays bounded.
_PLAYER_EVENT_LOG_CAP = 30


def _snapshot_moods(npcs: dict) -> dict[UUID, str]:
    """Capture current mood of every NPC by UUID."""
    return {uuid: npc.current_mood for uuid, npc in npcs.items()}


def _filter_item_targets(targets: list[str], npcs: dict) -> list[str]:
    """Return targets that are NOT NPC names (i.e. likely items/objects)."""
    npc_names_lower = {npc.name.lower() for npc in npcs.values()}
    return [target for target in targets if target.lower() not in npc_names_lower]


def _filter_known_npc_targets(targets: list[str], game_state: GameState) -> list[str]:
    """Keep only targets that match an NPC already known in the scene or game state."""
    scene = game_state.current_scene
    npcs = game_state.npcs

    known: set[str] = set()
    for npc in npcs.values():
        known.add(npc.name.lower())
        if hasattr(npc, "occupation") and npc.occupation:
            known.add(npc.occupation.lower())
    if scene:
        for snpc in scene.npcs_present:
            known.add(snpc.role.lower())

    return [target for target in targets if target.lower() in known]


def _apply_thread_updates(
    state: world_state_mod.WorldState,
    updates: list[chronicler_schema.WorldThreadUpdate],
    current_scene: int,
) -> None:
    """Apply chronicler thread updates in place.

    Unknown UUIDs are ignored so a hallucinating Chronicler cannot corrupt
    threads; a ``None`` status still bumps ``last_advanced_scene``.
    """
    by_uuid = {thread.uuid: thread for thread in state.threads}
    for update in updates:
        thread = by_uuid.get(update.thread_uuid)
        if thread is None:
            continue
        if update.status is not None:
            thread.status = update.status
        thread.last_advanced_scene = current_scene


def _ensure_npc_targets_in_scene(
    plan: Any,
    target_names: list[str],
    game_state: GameState,
    dlg: Any,
) -> None:
    """Filter targets and ensure NPC ones are represented in the scene.

    Unknown targets become SceneNPCs only when the Director asked for
    npc_generator; otherwise item names like "меч" turn into NPCs.
    """
    npc_targets = (
        target_names
        if "npc_generator" in plan_access.delegate_to(plan)
        else _filter_known_npc_targets(target_names, game_state)
    )
    dlg.ensure_targets_in_scene(npc_targets)


class PlanExecutor:
    """Executes a routing plan by coordinating sub-agents."""

    def __init__(
        self,
        *,
        game_state: GameState,
        events: director_events.EventProcessor,
        event_manager: EventManager,
        dialogue: Any,
        retaliation: director_retaliation.RetaliationHandler,
        npc_turns: Any,
        npc_ticker: npc_ticker_mod.NPCTicker,
        memory_manager: Any,
        scene_builder: Any,
        narrator: Any,
        npc_generator: Any,
        data_miner: Any,
        item_generator: Any,
        world_chronicler: Any | None = None,
        dramaturge: Any | None = None,
        register_npc_fn: Any = None,
    ) -> None:
        self._gs = game_state
        self._events = events
        self._event_manager = event_manager
        self._dialogue = dialogue
        self._retaliation = retaliation
        self._npc_turns = npc_turns
        self._npc_ticker = npc_ticker
        self._memory_manager = memory_manager
        self._scene_builder = scene_builder
        self._narrator = narrator
        self._npc_generator = npc_generator
        self._data_miner = data_miner
        self._item_generator = item_generator
        self._world_chronicler = world_chronicler
        self._dramaturge = dramaturge
        self._register_npc = register_npc_fn

    async def execute_plan(
        self,
        plan: Any,
        player_action: str,
        completed_events: list[GameEvent],
        *,
        run_npc_turns: bool = True,
    ) -> str:
        """Delegate to agents based on the routing plan and assemble output.

        ``run_npc_turns=False`` is only for the synthetic opening turn: the
        player has not acted yet, so no Actor may fire.
        """
        raw_outputs = turn_outputs.TurnOutputs(intent=plan.intent)
        action_type = plan.action_type
        is_aggressive = plan_access.is_aggressive(plan)

        # Log the player's action first: ahead of NPC reactions, and before _prepare_scene
        # clears the outgoing scene (a MOVE/SLEEP trigger belongs to the scene it ends).
        scene_log.append_player_action(self._gs, action_type, player_action, is_aggressive=is_aggressive)

        local_events = await self._process_events(completed_events)
        new_uuids = await self._dispatch_plan(plan, action_type, player_action, raw_outputs)

        if local_events:
            raw_outputs.completed_events = [ev.on_complete_description or ev.name for ev in local_events]

        if run_npc_turns:
            await self._resolve_npc_turns(action_type, player_action, raw_outputs, is_aggressive)
        self._npc_ticker.tick(raw_outputs, skip_uuids=new_uuids)
        # After the ticker, so NPCs it just evicted count as gone for tactical-goal expiry.
        tactical_mod.tick_tactical_ttl(self._gs)

        if raw_outputs.scene is not None:
            await self._handle_scene_change(raw_outputs, player_action, completed_events)
        elif raw_outputs.wait:
            await self._refresh_scene_ambience(raw_outputs, player_action, completed_events)

        self._append_player_event_log(raw_outputs)
        return await self._narrate_and_review(raw_outputs, player_action)

    def _append_player_event_log(self, raw_outputs: turn_outputs.TurnOutputs) -> None:
        """Append this turn's narrator-consumed highlights to the capped player event log.

        Reuses the Narrator's strings so the Character sidebar mirrors the prose.
        """
        player = self._gs.player
        player.player_event_log.extend(raw_outputs.new_npcs)
        player.player_event_log.extend(raw_outputs.completed_events)
        player.player_event_log.extend(raw_outputs.object_interactions)
        if len(player.player_event_log) > _PLAYER_EVENT_LOG_CAP:
            player.player_event_log = player.player_event_log[-_PLAYER_EVENT_LOG_CAP:]

    async def _dispatch_plan(
        self,
        plan: Any,
        action_type: str,
        player_action: str,
        raw_outputs: turn_outputs.TurnOutputs,
    ) -> set[UUID]:
        """Run scene prep + the action-specific handlers for the turn.

        Returns UUIDs of newly generated NPCs, passed to the ticker as ``skip_uuids``.
        """
        if action_type == "WAIT":
            raw_outputs.wait = True
            wait_reason = getattr(plan, "wait_reason", None)
            if wait_reason:
                raw_outputs.wait_reason = wait_reason
            return set()
        targets = plan_access.targets(plan)
        is_aggressive = plan_access.is_aggressive(plan)
        new_uuids = await self._prepare_scene(action_type, targets, player_action, raw_outputs)
        new_uuids |= await self._process_target_npcs(plan, player_action, raw_outputs)
        await self._run_action_handler(action_type, targets, player_action, is_aggressive, raw_outputs)
        return new_uuids

    async def _run_action_handler(
        self,
        action_type: str,
        targets: list[str],
        player_action: str,
        is_aggressive: bool,
        raw_outputs: turn_outputs.TurnOutputs,
    ) -> None:
        """Dispatch EXAMINE / INTERACT to the matching object handler (best-effort).

        ``is_aggressive`` only matters for INTERACT, where it triggers the
        proximity-witness broadcast so guards react to smashed objects.
        """
        if action_type == "EXAMINE":
            item_desc = await self._examine_items(targets, player_action)
            if item_desc:
                raw_outputs.item_examination = item_desc
        elif action_type == "INTERACT":
            await self._interact_with_objects(targets, player_action, is_aggressive, raw_outputs)

    async def _handle_scene_change(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        player_action: str,
        completed_events: list[GameEvent],
    ) -> None:
        """Run the scene-change side effects: rumour propagation + world chronicler."""
        self._events.propagate_rumors_for_turn(completed_events)
        if self._world_chronicler is not None:
            await self._advance_world_state(raw_outputs, player_action)

    async def _narrate_and_review(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        player_action: str,
    ) -> str:
        """Narrate the turn and run the Dramaturge pass on new-scene turns only.

        The new-scene gate bounds per-turn latency. Any exception from the review
        falls back to the raw Narrator output: the player must never see a
        half-rewritten passage.
        """
        narration = await self._narrator.execute(
            input_data=raw_outputs,
            context={
                _KEY_PLAYER_ACTION: player_action,
                _KEY_GAME_STATE: self._gs,
                "scene_history": self._gs.scene_conversation_log[-5:],
                # A passage the Dramaturge may rewrite must not stream: the player would watch it change.
                "stream_live": self._dramaturge is None or raw_outputs.scene is None,
            },
        )
        if self._dramaturge is None or raw_outputs.scene is None:
            return narration
        try:
            return await self._dramaturge.execute(
                input_data=narration,
                context={
                    _KEY_PLAYER_ACTION: player_action,
                    _KEY_GAME_STATE: self._gs,
                    "data_miner": self._data_miner,
                },
            )
        except Exception:
            logger.exception("Dramaturge execute() raised unexpectedly; returning raw Narrator output")
            reliability_metrics.record_fallback("director", "dramaturge_execute")
            return narration

    async def _advance_world_state(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        player_action: str,
    ) -> None:
        """Ask the World Chronicler to update world threads, life goals and mood.

        Offscreen events are scheduled via :meth:`EventProcessor.schedule_drafts`
        so the timeline boundary stays inside :mod:`cast.director_events`.
        """
        assert self._world_chronicler is not None
        response: chronicler_schema.ChroniclerResponse = await self._world_chronicler.execute(
            input_data=raw_outputs,
            context={_KEY_PLAYER_ACTION: player_action, _KEY_GAME_STATE: self._gs},
        )
        state = self._gs.world_state
        scene_number = self._gs.scene_number
        for draft in response.new_threads:
            state.threads.append(
                world_state_mod.WorldThread(
                    description=draft.description,
                    category=draft.category,
                    introduced_scene=scene_number,
                    involved_locations=[
                        location_id for location_id in draft.involved_locations if location_id in self._gs.locations
                    ],
                    involved_npcs=[npc_uuid for npc_uuid in draft.involved_npcs if npc_uuid in self._gs.npcs],
                    last_advanced_scene=scene_number,
                ),
            )
        _apply_thread_updates(state, response.thread_updates, scene_number)
        # After threads, so a draft's ``source_thread_uuid`` already exists.
        chronicler_goals.apply_goal_drafts(self._gs.npcs, response.goal_drafts)
        chronicler_goals.apply_goal_updates(self._gs.npcs, response.goal_updates)
        if response.world_mood is not None:
            state.world_mood = response.world_mood
        state.last_chronicled_scene = scene_number

        if response.scheduled_events:
            self._events.schedule_drafts(
                response.scheduled_events,
                now=self._gs.game_clock,
            )

    async def _refresh_scene_ambience(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        player_action: str,
        completed_events: list[GameEvent],
    ) -> None:
        """Populate ``raw_outputs.wait_context`` with living-world motion on WAIT turns.

        Runs after NPC turns and the ticker so departures are already reflected;
        ``completed_events`` comes from ``advance_and_resolve`` in :meth:`Director.act`.
        """
        if self._world_chronicler is not None:
            await self._advance_world_state(raw_outputs, player_action)

        location_id = self._gs.player.location_id
        raw_outputs.wait_context = turn_outputs.WaitContext(
            active_threads=self._collect_active_threads(location_id),
            on_shift_npcs=self._collect_on_shift_npcs(location_id),
            imminent_events=self._collect_imminent_events(location_id, completed_events),
            hours_waited=time_costs.BASE_ACTION_COSTS["WAIT"],
        )

    def _collect_active_threads(self, location_id: UUID | None) -> list[world_state_mod.WorldThread]:
        """Return open world threads whose ``involved_locations`` touch ``location_id``."""
        return [
            thread
            for thread in self._gs.world_state.threads
            if thread.status == "open" and location_id in thread.involved_locations
        ]

    def _collect_on_shift_npcs(self, location_id: UUID | None) -> list[str]:
        """Return player-facing labels for NPCs currently on-shift at ``location_id``.

        Empty when the location is unknown; the WAIT turn still works then.
        """
        if location_id is None or location_id not in self._gs.locations:
            return []
        labels: list[str] = []
        for npc_uuid in self._gs.locations[location_id].npcs_present:
            npc = self._gs.npcs.get(npc_uuid)
            if npc is not None and npc_ticker_mod.is_on_shift(npc.occupation, self._gs.game_time):
                labels.append(npc.label_for_player(self._gs, npc.occupation or "resident"))
        return labels

    def _collect_imminent_events(
        self,
        location_id: UUID | None,
        completed_events: list[GameEvent],
    ) -> list[str]:
        """Return lines for events completed this turn plus pending local events within the lookahead."""
        lines = [ev.on_complete_description or ev.name for ev in completed_events]
        lookahead = self._gs.game_clock + _WAIT_EVENT_LOOKAHEAD_HOURS
        for pending in self._event_manager.get_pending_events():
            if pending.location_id == location_id and pending.completes_at <= lookahead:
                lines.append(pending.on_complete_description or pending.name)
        return lines

    async def _resolve_npc_turns(
        self,
        action_type: str,
        player_action: str,
        raw_outputs: turn_outputs.TurnOutputs,
        is_aggressive: bool = False,
    ) -> None:
        """Resolve NPC autonomous turns for turn-counting or aggressive actions.

        Aggressive turns bypass the ``TURN_COUNTING_ACTIONS`` gate: the router
        sometimes labels a punch ``OTHER`` while flagging it aggressive, and
        bystanders must react to visible violence regardless.
        """
        if action_type not in TURN_COUNTING_ACTIONS and not is_aggressive:
            return
        npc_actions = await self._npc_turns.resolve_npc_turns(
            player_action,
            witnessed_events=raw_outputs.witnessed_events,
            is_aggressive=is_aggressive,
            player_action_type=action_type,
        )
        await chronicler_goals.resolve_actions_aftermath(npc_actions, self._gs, self._memory_manager)
        if npc_actions:
            raw_outputs.npc_turns = [
                turn_outputs.NPCTurnEntry(
                    npc_uuid=npc_act.npc_uuid,
                    npc_name=npc_act.npc_name,
                    action=npc_act.action_description,
                    action_type=npc_act.action_type,
                )
                for npc_act in npc_actions
            ]

    async def _process_events(self, completed_events: list[GameEvent]) -> list[GameEvent]:
        """Partition events, process remote ones, return local events."""
        local, remote = self._events.partition_events(completed_events)
        if local:
            await npc_social_events.process_social_effects(local, self._gs, self._memory_manager)
        if remote:
            await self._events.process_remote_events(remote)
        return local

    async def _process_target_npcs(
        self,
        plan: Any,
        player_action: str,
        raw_outputs: turn_outputs.TurnOutputs,
    ) -> set[UUID]:
        """Ensure targeted NPCs exist in the scene, run interactions.

        Returns freshly generated NPC UUIDs so the ticker never evicts an NPC
        that did not exist before this turn.
        """
        dlg = self._dialogue
        target_names = plan_access.targets(plan)
        new_uuids: set[UUID] = set()
        if target_names:
            _ensure_npc_targets_in_scene(plan, target_names, self._gs, dlg)
            new_npcs = await dlg.init_scene_npcs(
                self._npc_generator,
                self._register_npc,
                self._item_generator,
            )
            if new_npcs:
                raw_outputs.new_npcs = [npc.label_for_player(self._gs, npc.occupation) for npc in new_npcs]
                new_uuids = {npc.uuid for npc in new_npcs}

        should_talk = dlg.targets_match_scene_npcs(target_names) or "actor" in plan_access.delegate_to(plan)
        if should_talk or plan.action_type == "TALK":
            await self._run_interactions(
                player_action,
                target_names,
                plan_access.is_aggressive(plan),
                raw_outputs,
                plan_access.contest_as_dict(plan),
            )
        return new_uuids

    async def _prepare_scene(
        self,
        action_type: str,
        targets: list[str],
        player_action: str,
        raw_outputs: turn_outputs.TurnOutputs,
    ) -> set[UUID]:
        """Build the scene if needed and initialise any uninitialised NPCs.

        Rebuilds only on MOVE/SLEEP or when there is no scene, so EXPLORE/LOOK
        keeps pre-seeded NPCs. Returns freshly generated NPC UUIDs for the
        ticker's ``skip_uuids`` (a newly placed bartender is not evicted on arrival).
        """
        needs_rebuild = self._gs.current_scene is None or action_type in SCENE_CHANGING_ACTIONS
        # Skip rebuild when MOVE targets are all NPCs already in the scene
        # (e.g. "walk to the guard" — no location change).
        if needs_rebuild and action_type == "MOVE" and targets:
            needs_rebuild = not scene_place.all_targets_in_scene(targets, self._gs)
        if needs_rebuild:
            scene = await self._scene_builder.execute(
                input_data=player_action,
                context={_KEY_GAME_STATE: self._gs},
            )
            raw_outputs.scene = scene
            await self._swap_in_scene(scene, is_move=action_type == "MOVE")

        new_npcs = await self._dialogue.init_scene_npcs(
            self._npc_generator,
            self._register_npc,
            self._item_generator,
        )
        # Needs stable UUIDs: mirror life-tier KILL/PURSUE into tactical goals for this turn's Actor pass.
        tactical_mod.promote_life_goals_on_sight(self._gs)
        return {npc.uuid for npc in new_npcs}

    async def _swap_in_scene(self, scene: Any, *, is_move: bool) -> None:
        """Retire the outgoing scene, then pin *scene* to its place and seat its residents.

        A MOVE (or the very first scene) may open a new place; any other
        rebuild (e.g. SLEEP) keeps the player where they are unless the
        Scene Builder named a known place (see :mod:`cast.scene_place`).
        """
        outgoing = self._gs.current_scene
        if outgoing is not None:
            # Clear only after consolidation; with no outgoing scene the opening action stays in the log.
            await self._consolidate_outgoing_scene(outgoing)
            self._gs.scene_action_log = []
        self._gs.current_scene = scene
        self._gs.scene_number += 1
        self._gs.scene_conversation_log = []
        scene_place.enter_scene(self._gs, scene, allow_new_place=is_move or outgoing is None)

    async def _consolidate_outgoing_scene(self, outgoing_scene: Any) -> None:
        """Persist the outgoing scene's action log as long-term memory (best-effort).

        Failures must not abort the turn; the caller clears the log regardless,
        otherwise the next swap would double-write it.
        """
        try:
            await scene_log.consolidate_outgoing_scene(self._memory_manager, self._gs, outgoing_scene)
        except Exception:
            logger.exception(
                "Scene consolidation failed (location={}, log_entries={}); skipping enrichment for this scene",
                getattr(outgoing_scene, "location_id", None),
                len(self._gs.scene_action_log),
            )
            reliability_metrics.record_fallback("director", "scene_consolidation")

    async def _examine_items(self, targets: list[str], player_action: str) -> list[str]:
        """Examine items from scene or NPC inventories via the ItemGenerator."""
        item_targets = _filter_item_targets(targets, self._gs.npcs)
        if not item_targets or not self._item_generator:
            return []

        hint = doi_mod.scene_hint(self._gs)
        return list(
            await asyncio.gather(
                *(
                    self._item_generator.execute(
                        input_data=name,
                        context={"mode": "examine", _KEY_GAME_STATE: self._gs, "context_hint": hint},
                    )
                    for name in item_targets
                )
            )
        )

    async def _interact_with_objects(
        self,
        targets: list[str],
        player_action: str,
        is_aggressive: bool,
        raw_outputs: turn_outputs.TurnOutputs,
    ) -> None:
        """Resolve INTERACT actions whose targets are pure scene objects.

        NPC targets (by name or scene role) are left to the dialogue pipeline.
        Aggressive interactions broadcast witness records and threaten guards.
        """
        object_targets = self._pure_object_targets(targets)
        if not object_targets:
            return
        interaction = await doi_mod.apply_object_interactions(
            self._item_generator,
            object_targets,
            player_action,
            self._gs,
            self._memory_manager,
        )
        if interaction.narrations:
            raw_outputs.object_interactions = interaction.narrations
        if is_aggressive and any(interaction.deltas):
            self._publish_witnesses(
                raw_outputs,
                lambda location_id: [
                    director_witness.build_object_smash_witness(target, delta, player_action, location_id)
                    for target, delta in zip(object_targets, interaction.deltas)
                    if delta
                ],
            )

    def _publish_witnesses(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        build_records: Callable[[UUID | None], list[director_witness.WitnessedAggression]],
    ) -> None:
        """Broadcast :class:`WitnessedAggression` records + bump guard moods.

        Records reach the same-turn NPC prompt; neutral guards flip to
        ``"threatened"``. An attacked NPC target is already past ``"neutral"``,
        so :func:`bump_guard_moods` skips it.
        """
        scene = self._gs.current_scene
        if scene is None:
            return
        raw_outputs.witnessed_events.extend(build_records(scene.location_id))
        if raw_outputs.witnessed_events:
            director_witness.bump_guard_moods(self._gs, self._guard_witness_uuids())

    def _guard_witness_uuids(self) -> list[UUID]:
        """Return UUIDs of guard-occupation witnesses in the current scene."""
        return [
            uuid
            for uuid in npc_common.initialised_scene_witnesses(self._gs)
            if director_witness.is_guard_occupation(self._gs.npcs[uuid].occupation)
        ]

    def _pure_object_targets(self, targets: list[str]) -> list[str]:
        """Return targets that match neither an NPC name nor a scene role.

        So ``"guard"`` matching a SceneNPC role without an ``NPCCard`` never
        reaches the object-interaction handler.
        """
        npc_matches = {target.lower() for target in _filter_known_npc_targets(targets, self._gs)}
        return [target for target in targets if target.lower() not in npc_matches]

    async def _run_interactions(
        self,
        player_action: str,
        target_names: list[str],
        is_aggressive: bool,
        raw_outputs: turn_outputs.TurnOutputs,
        contest_info: dict | None = None,
    ) -> None:
        """Run NPC dialogue and retaliation checks.

        Aggressive turns bump ``hostility_level`` deterministically before dialogue.
        NPCs already engaged by a combat contest skip retaliation (no redundant
        Actor call) unless their hostility crossed the threshold, in which case
        they are forced to counter-attack.
        """
        mood_snapshot = _snapshot_moods(self._gs.npcs)
        force_uuids = hostility.apply_aggressive_turn(self._gs, target_names, player_action) if is_aggressive else set()
        if is_aggressive and target_names:
            self._publish_witnesses(
                raw_outputs,
                lambda location_id: [
                    director_witness.build_npc_attack_witness(name, player_action, location_id) for name in target_names
                ],
            )
            # Tactical DEFEND gives threshold-crossing NPCs a concrete next-turn intent.
            tactical_mod.assign_defend_goals_from_aggression(self._gs, force_uuids, player_action)

        dialogue_entries, combat_engaged = await self._dialogue.handle_dialogue(
            player_action,
            target_names,
            is_aggressive=is_aggressive,
            contest_info=contest_info,
        )
        if dialogue_entries:
            raw_outputs.dialogue = [turn_outputs.DialogueEntry(**entry) for entry in dialogue_entries]

        retaliation_entries = await self._retaliation.check_retaliation(
            mood_snapshot,
            skip_uuids=combat_engaged - force_uuids,
            force_uuids=force_uuids,
        )
        if retaliation_entries:
            await self._dialogue.summarize_retaliations(retaliation_entries, player_action)
            raw_outputs.dialogue.extend(turn_outputs.DialogueEntry(**entry) for entry in retaliation_entries)
