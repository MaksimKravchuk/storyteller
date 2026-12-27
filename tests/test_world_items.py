"""World items through persistence, movement and observer prompts."""

import json

import allure
import pytest

from db.converters.npc import npc_to_row, row_to_npc
from db.converters.world import dict_to_world_state, player_to_row, row_to_player, world_state_to_dict
from models.game_state import GameState
from models.npc_card import NPCCard

pytestmark = [allure.epic("Game Engine"), allure.feature("World items"), allure.story("Persistent possessions")]

PHONE = {
    "category": "item",
    "name": "smartphone",
    "description": "smartphone with a camera",
    "placement": "held",
    "anachronism": {"visible": "black glass slab", "inspection": "precisely spaced holes"},
}
BAG = {"category": "item", "name": "bag", "container": "open", "placement": "worn"}
CASH = {"category": "money", "currency": "denarii", "amount": 10}
KNIFE = {
    "category": "weapon",
    "name": "Knife",
    "weapon_class": "blade",
    "description": "folding",
    "appearance": "ivory grip",
    "characteristics": ["8 cm", "sharp"],
}


@allure.title("Equipment keeps identity through JSON and legacy saves load for either character")
def test_inventory_roundtrip(game_state: GameState):
    items = [PHONE, BAG, CASH, KNIFE, {"category": "clothing", "name": "cloak"}]
    player = game_state.player.model_validate({"inventory": items})
    npc = NPCCard.model_validate({"name": "Sailor", "inventory": items})
    for owner, row, load in [
        (player, player_to_row(player, "game"), row_to_player),
        (npc, npc_to_row(npc, "game"), row_to_npc),
    ]:
        row["inventory"] = json.loads(json.dumps(row["inventory"]))
        assert load(row).inventory == owner.inventory
        row["inventory"] = ["loose brass key (old)"]
        assert load(row).inventory[0].name == "loose brass key (old)"
    assert {i.uuid for i in npc.inventory}.isdisjoint(i.uuid for i in player.inventory)
    assert player.inventory[3].summary == "Knife (blade, folding, ivory grip, 8 cm, sharp)"
    assert player.inventory[2].summary == "10 denarii"
    state = game_state.world_state
    state.ground[player.uuid] = player.inventory
    assert dict_to_world_state(world_state_to_dict(state)) == state


@allure.title("A bag travels intact between player, scene and NPC. Closed contents stay private and inaccessible")
def test_move_and_inspect(game_state):
    from cast.director.context import build_context_vars
    from cast.director.world_effects import apply_inventory
    from cast.scene.observations import observations
    from cast.scene.visible_entities import collect_visible_entities
    from cast.schemas.world_effect import ItemChange, WorldEffect
    from interfaces.web.views import build_character_info
    from models.inventory import inventory_entries
    from models.scene import Scene, SceneNPC

    gs = game_state
    guard = NPCCard(name="Marcus")
    gs.npcs[guard.uuid] = guard
    scene = Scene(location_id=gs.uuid, npcs_present=[SceneNPC(role="guard", uuid=guard.uuid)])
    gs.current_scene = scene
    gs.player.inventory = inventory_entries([BAG, PHONE, {**BAG, "name": "purse"}], gs.player.uuid)
    bag, phone, purse = gs.player.inventory

    def move(item, **fields):
        return apply_inventory(gs, WorldEffect(item_changes=[ItemChange(item_id=str(item.uuid), **fields)]))

    assert move(phone, destination=str(bag.uuid))
    assert move(purse, destination=str(bag.uuid))
    assert not move(bag, destination=str(bag.uuid))
    assert not move(bag, destination=str(purse.uuid))
    assert not move(bag, destination="unknown")
    assert len(observations(gs, guard)) == 1
    assert move(bag, opened=False)
    assert not observations(gs, guard)
    assert not build_character_info(gs).inventory[0].contents
    assert not move(phone, destination="ground")
    assert move(bag, destination="ground")
    assert not gs.player.inventory
    assert build_context_vars(gs)["points_of_interest"] == "bag"
    assert not scene.points_of_interest
    assert [e.id for e in collect_visible_entities(scene, gs, None) if e.kind == "item"] == [str(bag.uuid)]
    gs.world_state = dict_to_world_state(world_state_to_dict(gs.world_state))
    assert move(bag, opened=True)
    assert move(phone, destination=str(guard.uuid), placement="held")
    assert guard.inventory[0].uuid == phone.uuid and guard.inventory[0].owner_id == gs.player.uuid
    assert guard.inventory[0].observed() == "black glass slab"
    assert move(bag, destination="player")
    assert gs.player.inventory[0].contents[0].uuid == purse.uuid
    assert not gs.world_state.ground[scene.location_id]


@allure.title("Duplicate knives and partial payments are resolved atomically")
def test_debit(game_state):
    from cast.director.world_effects import apply_inventory
    from cast.schemas.world_effect import WorldEffect

    def apply(**kwargs):
        return apply_inventory(game_state, WorldEffect.model_validate(kwargs))

    assert apply(inventory_add=[CASH, {**CASH, "amount": 2}, KNIFE, KNIFE, {**CASH, "currency": "gold"}])
    bag = game_state.player.inventory
    coins, first, second, gold = bag
    assert coins.summary == "12 denarii"
    assert not apply(inventory_remove=["Knife"])
    assert not apply(inventory_remove=[str(second.uuid), {**CASH, "amount": 13}])
    assert len(bag) == 4
    assert apply(inventory_remove=[str(second.uuid), {**CASH, "amount": 2}])
    assert [i.summary for i in bag] == ["10 denarii", first.summary, "10 gold"]
    assert bag[1].uuid == first.uuid
    assert apply(inventory_remove=[CASH])
    assert bag == [first, gold]


@allure.title("Character creation expands text and worn gear once in the chosen setting")
@pytest.mark.asyncio
async def test_start(simple_setting):
    from unittest.mock import AsyncMock, patch

    from cast.performers.item_generator import ItemGenerator
    from cast.schemas.responses import StartingEquipment
    from engine.game_engine import GameEngine
    from models.player_character_input import PlayerCharacterInput
    from tests.test_game_engine_lifecycle import _StartGameHarness

    engine = GameEngine()
    gear = StartingEquipment.model_validate(
        {
            "appearance": "brown hair",
            "items": [PHONE],
            "outfit": [{**PHONE, "category": "clothing", "name": "jeans", "placement": "worn"}],
        }
    )
    with (
        _StartGameHarness(simple_setting),
        patch.object(ItemGenerator, "_send_json", new=AsyncMock(return_value=gear)) as generate,
    ):
        await engine.start_game(
            "Rome", character=PlayerCharacterInput(appearance="brown hair, jeans", inventory=["phone"])
        )
    state, _, _ = engine.assert_running()
    assert state.player.appearance == "brown hair"
    assert [e.name for e in state.player.inventory] == ["smartphone", "jeans"]
    assert all(e.owner_id == state.player.uuid for e in state.player.inventory)
    generate.assert_awaited_once()
    prompt = generate.call_args.args[0]
    assert "jeans" in prompt and "phone" in prompt and simple_setting.time_period in prompt


@allure.title("Only accessible balances count, including through nested open containers")
def test_wallet():
    from models.inventory import Money, inventory_entries, remove_item

    wallet = inventory_entries([BAG, CASH])
    wallet[0].contents = inventory_entries([BAG])
    wallet[0].contents[0].contents = inventory_entries([CASH])
    assert remove_item(wallet, Money(category="money", currency="DENARII", amount=13))
    assert wallet[1].summary == "7 denarii"
    assert not wallet[0].contents[0].contents
    locked = inventory_entries([{**BAG, "container": "locked"}])
    locked[0].contents = inventory_entries([CASH])
    assert not remove_item(locked, Money(category="money", currency="denarii", amount=1))
    assert locked[0].contents[0].summary == "10 denarii"


@allure.title("A fully hidden action never falls back to private text in the observer log")
def test_hidden_action():
    from cast.director.stage import Turn
    from cast.schemas.action_plan import InteractPlan
    from cast.schemas.turn_outputs import TurnOutputs

    plan = InteractPlan(intent="hide phone", targets=["phone"], observable_action="")
    turn = Turn(
        plan=plan, player_action="I secretly check my smartphone", is_scene_entry=False, raw_outputs=TurnOutputs()
    )
    assert turn.observed_action == ""
