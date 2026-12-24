"""GameRepository — single persistence layer for all game data."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from db.repo_accounts import AccountStore, FeedbackStore
from db.repo_admin import AdminQueries
from db.repo_ai_logs import AILogStore, TurnEventStore
from db.repo_loader import LoadedState, load_state
from db.repo_saver import save_state
from db.repo_sessions import SessionStore
from db.repo_settings import AdminSettingsStore
from db.repo_web_games import WebGameStore
from knowledge.graph import KnowledgeGraph
from models.game_state import GameState
from timeline.event import GameEvent


class GameRepository:
    """One database session's worth of stores, plus full game-state save/load."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.admin = AdminQueries(session)
        self.ai_logs = AILogStore(session)
        self.turn_events = TurnEventStore(session)
        self.sessions = SessionStore(session)
        self.web_games = WebGameStore(session)
        self.settings = AdminSettingsStore(session)
        self.accounts = AccountStore(session)
        self.feedback = FeedbackStore(session)

    async def rollback(self) -> None:
        """Roll back the current transaction (use after a failed op to reuse the session)."""
        await self._session.rollback()

    async def commit(self) -> None:
        """Commit the current transaction before returning a player-visible response."""
        await self._session.commit()

    async def load_game_state(self, session_id: str) -> LoadedState | None:
        """Load full game state. Returns None if no game exists for this session."""
        return await load_state(self._session, session_id)

    async def save_game_state(
        self,
        session_id: str,
        game_state: GameState,
        knowledge_graph: KnowledgeGraph,
        events: list[GameEvent],
    ) -> None:
        """Persist full game state to PG."""
        await save_state(self._session, session_id, game_state, knowledge_graph, events)
