"""SQLAlchemy table definitions (Core style, not ORM-mapped)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import BYTEA, JSONB, TIMESTAMP, UUID

from defaults.entitlements import USER_PLAN_ADMIN, USER_PLAN_FRIEND_BETA

metadata = MetaData()

_UUID = UUID(as_uuid=True)
_FLOAT: Float[Any] = Float()
_TINY_STR = String(16)
_SHORT_STR = String(32)
_TZ_TS = TIMESTAMP(timezone=True)


def _uuid_pk_column(*, generated: bool = True) -> Column[Any]:
    """UUID primary key; ``generated=False`` when the domain model always supplies the id."""
    if generated:
        return Column("id", _UUID, primary_key=True, server_default=func.gen_random_uuid())
    return Column("id", _UUID, primary_key=True)


def _fk_cascade(target: str, column_name: str, **kwargs: Any) -> Column[Any]:
    return Column(column_name, _UUID, ForeignKey(target, ondelete="CASCADE"), **kwargs)


def _fk_game_state_col(**kwargs: Any) -> Column[Any]:
    return _fk_cascade("game_states.id", "game_state_id", nullable=False, **kwargs)


def _fk_session_col(**kwargs: Any) -> Column[Any]:
    return _fk_cascade("sessions.id", "session_id", **kwargs)


def _now_ts_col(name: str = "created_at") -> Column[Any]:
    return Column(name, _TZ_TS, nullable=False, server_default=func.now())


def _json_array_col(name: str) -> Column[Any]:
    return Column(name, JSONB, nullable=False, server_default="[]")


def _json_object_col(name: str) -> Column[Any]:
    return Column(name, JSONB, nullable=False, server_default="{}")


def _text_col(name: str, default: str = "") -> Column[Any]:
    return Column(name, Text, nullable=False, server_default=default)


def _nullable_text_col(name: str) -> Column[Any]:
    return Column(name, Text, nullable=True)


def _int_zero_col(name: str) -> Column[Any]:
    return Column(name, Integer, nullable=False, server_default="0")


accounts = Table(
    "accounts",
    metadata,
    _uuid_pk_column(),
    Column("supabase_user_id", String(128), nullable=False),
    Column("email", Text, nullable=False),
    Column("plan", _SHORT_STR, nullable=False, server_default="friend_beta"),
    Column("is_admin", Boolean, nullable=False, server_default="false"),
    Column("mature_content", Boolean, nullable=False, server_default="false"),
    _now_ts_col(),
    _now_ts_col("updated_at"),
    CheckConstraint(
        f"plan IN ('{USER_PLAN_FRIEND_BETA}', '{USER_PLAN_ADMIN}')",
        name="ck_accounts_plan_allowed",
    ),
    UniqueConstraint("supabase_user_id", name="uq_accounts_supabase_user_id"),
)

beta_invites = Table(
    "beta_invites",
    metadata,
    _uuid_pk_column(),
    Column("email", Text, nullable=False),
    Column("status", _SHORT_STR, nullable=False, server_default="invited"),
    Column("invited_by", _UUID, nullable=True),
    Column("invited_at", _TZ_TS, nullable=False, server_default=func.now()),
    Column("accepted_at", _TZ_TS, nullable=True),
    _now_ts_col(),
    UniqueConstraint("email", name="uq_beta_invites_email"),
)

sessions = Table(
    "sessions",
    metadata,
    _uuid_pk_column(),
    Column("web_player_id", _UUID, nullable=True),
    Column("state", _SHORT_STR, nullable=False, server_default="idle"),
    Column("language", _SHORT_STR, nullable=False, server_default="English"),
    _nullable_text_col("title"),
    Column("archived_at", _TZ_TS, nullable=True),
    _now_ts_col(),
    _now_ts_col("updated_at"),
    Index("idx_sessions_web_player_id", "web_player_id"),
)

game_states = Table(
    "game_states",
    metadata,
    _uuid_pk_column(),
    _fk_session_col(unique=True, nullable=False),
    _int_zero_col("turn_count"),
    _int_zero_col("round_number"),
    _int_zero_col("scene_number"),
    Column("game_clock", _FLOAT, nullable=False, server_default="0.0"),
    Column("game_time", _TINY_STR, nullable=False, server_default="morning"),
    _json_array_col("conversation_log"),
    _json_array_col("scene_conversation_log"),
    _json_array_col("scene_action_log"),
    Column("pending_clarification", JSONB, nullable=True),
    Column("world_state", JSONB, nullable=True),
    _now_ts_col(),
)

settings = Table(
    "settings",
    metadata,
    _uuid_pk_column(),
    _fk_game_state_col(unique=True),
    Column("name", Text, nullable=False),
    Column("time_period", Text, nullable=False),
    Column("region", Text, nullable=False),
    Column("summary", Text, nullable=False),
    _json_array_col("key_persons"),
    _json_array_col("key_events"),
    _json_array_col("locations_data"),
    _json_array_col("traditions"),
    _json_array_col("technologies"),
    _text_col("social_structure"),
)

players = Table(
    "players",
    metadata,
    _uuid_pk_column(),
    _fk_game_state_col(unique=True),
    Column("name", String(128), nullable=False, server_default="Player"),
    _nullable_text_col("location_id"),
    _json_array_col("inventory"),
    _text_col("appearance"),
    _text_col("physical_status", "healthy"),
    _json_array_col("known_npcs"),
    _json_array_col("player_event_log"),
    _json_array_col("learned_facts"),
)

locations = Table(
    "locations",
    metadata,
    _uuid_pk_column(generated=False),
    _fk_game_state_col(),
    Column("name", Text, nullable=False),
    _text_col("description"),
    _nullable_text_col("parent_location_id"),
    Column("location_type", _SHORT_STR, nullable=False, server_default="generic"),
    _json_array_col("tags"),
    _json_array_col("connected_locations"),
    _json_array_col("npcs_present"),
    _json_array_col("points_of_interest"),
    _json_object_col("object_states"),
    Index("idx_locations_game_state", "game_state_id"),
)

npcs = Table(
    "npcs",
    metadata,
    _uuid_pk_column(generated=False),
    _fk_game_state_col(),
    Column("name", Text, nullable=False),
    _text_col("biography"),
    _text_col("appearance"),
    _text_col("short_descriptor"),
    _text_col("occupation"),
    _json_array_col("personality_traits"),
    _text_col("speech_style"),
    _text_col("knowledge_scope", "local"),
    _json_object_col("attributes"),
    _json_array_col("inventory"),
    _nullable_text_col("location_id"),
    _json_object_col("relationships"),
    _json_array_col("conversation_history"),
    _text_col("current_mood", "neutral"),
    _text_col("physical_status", "healthy"),
    _int_zero_col("hostility_level"),
    _json_array_col("recent_hostile_actions"),
    _json_object_col("values_vector"),
    Column("life_goal", JSONB, nullable=True),
    Column("tactical_goal", JSONB, nullable=True),
    Index("idx_npcs_game_state", "game_state_id"),
)

scenes = Table(
    "scenes",
    metadata,
    _uuid_pk_column(generated=False),
    _fk_game_state_col(),
    Column("is_current", Boolean, nullable=False, server_default="false"),
    _int_zero_col("scene_number"),
    Column("location_id", Text, nullable=False),
    _text_col("description"),
    _json_array_col("npcs_present"),
    _json_array_col("points_of_interest"),
    _text_col("ambient_description"),
    _text_col("time_of_day", "day"),
    _text_col("narrated_text"),
    Index("idx_scenes_game_state", "game_state_id"),
)

knowledge_nodes = Table(
    "knowledge_nodes",
    metadata,
    _uuid_pk_column(generated=False),
    _fk_game_state_col(),
    Column("content", Text, nullable=False),
    Column("scope", _TINY_STR, nullable=False, server_default="local"),
    Column("source", _TINY_STR, nullable=False, server_default="fact"),
    Column("canon", _TINY_STR, nullable=False, server_default="historical"),
    _int_zero_col("required_education"),
    _json_array_col("tags"),
    _nullable_text_col("location_id"),
    Column("timestamp", _FLOAT, nullable=True),
    Column("salience", _FLOAT, nullable=False, server_default="0.5"),
    Column("valence", _FLOAT, nullable=False, server_default="0.0"),
    Column("charge_intensity", _FLOAT, nullable=False, server_default="0.0"),
    _text_col("charge_category"),
    _nullable_text_col("subject"),
    _nullable_text_col("object"),
    _nullable_text_col("action"),
    _nullable_text_col("outcome"),
    _nullable_text_col("subject_id"),
    Index("idx_kn_game_state", "game_state_id"),
    Index("idx_kn_scope", "game_state_id", "scope"),
    Index("idx_kn_tags", "tags", postgresql_using="gin"),
)

knowledge_edges = Table(
    "knowledge_edges",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    _fk_game_state_col(),
    Column("from_node_id", _UUID, nullable=False),
    Column("to_node_id", _UUID, nullable=False),
    Column("edge_type", _SHORT_STR, nullable=False, server_default="related_to"),
    _json_object_col("metadata_"),
    Index("idx_ke_from", "game_state_id", "from_node_id"),
    Index("idx_ke_to", "game_state_id", "to_node_id"),
)

ai_call_logs = Table(
    "ai_call_logs",
    metadata,
    _uuid_pk_column(),
    _fk_session_col(nullable=False),
    Column("turn_number", Integer, nullable=True),
    _nullable_text_col("user_id"),
    Column("game_state_id", _UUID, nullable=True),
    Column("agent_name", String(64), nullable=False),
    Column("model", String(128), nullable=False),
    Column("system_prompt", Text, nullable=False),
    Column("messages", JSONB, nullable=False),
    Column("response_content", Text, nullable=False),
    Column("prompt_tokens", Integer, nullable=True),
    Column("completion_tokens", Integer, nullable=True),
    Column("duration_ms", Integer, nullable=True),
    Column("call_sequence", Integer, nullable=True),
    Column("parent_agent", String(64), nullable=True),
    _now_ts_col(),
    Index("idx_ai_calls_session", "session_id"),
    Index("idx_ai_calls_session_turn", "session_id", "turn_number"),
    Index("idx_ai_calls_created", "created_at"),
    Index("idx_ai_calls_user_created", "user_id", "created_at"),
    Index("idx_ai_calls_model_created", "model", "created_at"),
    Index("idx_ai_calls_game_state", "game_state_id"),
)

turn_events = Table(
    "turn_events",
    metadata,
    _uuid_pk_column(),
    _fk_session_col(nullable=False),
    Column("turn_number", Integer, nullable=True),
    Column("scene_number", Integer, nullable=True),
    Column("event_type", _SHORT_STR, nullable=False),
    Column("agent_name", String(64), nullable=True),
    Column("npc_id", _UUID, nullable=True),
    Column("payload", JSONB, nullable=False),
    Column("sequence", Integer, nullable=True),
    _now_ts_col(),
    Index("idx_turn_events_session_turn", "session_id", "turn_number"),
    Index("idx_turn_events_session_npc", "session_id", "npc_id"),
    Index("idx_turn_events_type", "event_type"),
)

game_events = Table(
    "game_events",
    metadata,
    _uuid_pk_column(generated=False),
    _fk_game_state_col(),
    Column("name", Text, nullable=False),
    Column("scheduled_at", _FLOAT, nullable=False),
    Column("duration", _FLOAT, nullable=False),
    Column("completes_at", _FLOAT, nullable=False),
    Column("status", _TINY_STR, nullable=False, server_default="pending"),
    _nullable_text_col("owner_id"),
    _nullable_text_col("location_id"),
    Column("scope", _TINY_STR, nullable=False, server_default="local"),
    _json_array_col("effects"),
    _text_col("on_complete_description"),
    Index("idx_events_game_state", "game_state_id"),
)

# Key-value store for operator-mutable runtime settings (model overrides, etc.).
# Empty table ⇒ engine falls back to env-var defaults. See db/repo_settings.py.
admin_settings = Table(
    "admin_settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("provider", Text, nullable=False),
    Column("model_id", Text, nullable=False),
    _now_ts_col("updated_at"),
)

beta_feedback = Table(
    "beta_feedback",
    metadata,
    _uuid_pk_column(),
    Column("user_id", _UUID, nullable=False),
    _nullable_text_col("user_email"),
    _fk_cascade("game_states.id", "game_id", nullable=False),
    Column("turn_number", Integer, nullable=True),
    Column("category", _SHORT_STR, nullable=False),
    Column("message", Text, nullable=False),
    _now_ts_col(),
    Index("idx_beta_feedback_created", "created_at"),
    Index("idx_beta_feedback_game", "game_id"),
    Index("idx_beta_feedback_user_created", "user_id", "created_at"),
)


# Story library poster: a deterministic playbill captured after the prologue,
# plus an optional on-demand illustration (one per story).
story_posters = Table(
    "story_posters",
    metadata,
    _fk_session_col(primary_key=True),
    Column("playbill", JSONB, nullable=False),
    Column("image", BYTEA, nullable=True),
    Column("image_mime", _SHORT_STR, nullable=True),
    Column("image_created_at", _TZ_TS, nullable=True),
    _now_ts_col(),
)
