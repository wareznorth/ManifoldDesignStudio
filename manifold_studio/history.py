"""Bounded project history with transactional navigation and a save point.

Only editable project records are retained. CAD results and external file bytes
are never cached here: callers rebuild a proposed target before accepting it.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass

from .model import Project


@dataclass(frozen=True)
class HistoryTarget:
    """Detached navigation candidate; accepting it is a separate operation."""

    project: Project
    selected_id: str | None
    description: str
    token: int
    from_token: int
    direction: str


@dataclass
class _State:
    project: Project
    selected_id: str | None
    description: str
    token: int


class ProjectHistory:
    """A linear, bounded sequence of immutable-by-ownership project snapshots.

    Call ``record`` only after a successful project operation. For Undo/Redo,
    obtain a detached target, rebuild its project using the regular validation
    path, and call ``accept`` only when the rebuild succeeds. A failed or stale
    target leaves both history directions and the clean marker unchanged.
    """

    def __init__(self, max_states: int = 50):
        if type(max_states) is not int or not 1 <= max_states <= 50:
            raise ValueError("History must retain between one and fifty project states.")
        self.max_states = max_states
        self._states: list[_State] = []
        self._index = -1
        self._serial = 0
        self._clean_token: int | None = None

    def _next_token(self):
        self._serial += 1
        return self._serial

    @staticmethod
    def _copy(project):
        if not isinstance(project, Project):
            raise TypeError("Project history accepts Project records only.")
        return copy.deepcopy(project)

    def reset(self, project: Project, selected_id: str | None = None, *, clean: bool = True):
        """Start a distinct document; old navigation targets become invalid."""
        state = _State(self._copy(project), selected_id, "", self._next_token())
        self._states = [state]
        self._index = 0
        self._clean_token = state.token if clean else None

    @property
    def state_count(self):
        return len(self._states)

    @property
    def current_project(self):
        """Return a detached copy, never the retained history snapshot."""
        return self._copy(self._states[self._index].project) if self._states else None

    @property
    def current_selected_id(self):
        return self._states[self._index].selected_id if self._states else None

    @property
    def dirty(self):
        return bool(self._states and self._states[self._index].token != self._clean_token)

    @property
    def can_undo(self):
        return self._index > 0

    @property
    def can_redo(self):
        return 0 <= self._index < len(self._states) - 1

    @property
    def undo_text(self):
        return "Undo " + self._states[self._index].description if self.can_undo else "Undo"

    @property
    def redo_text(self):
        return "Redo " + self._states[self._index + 1].description if self.can_redo else "Redo"

    def update_selection(self, selected_id: str | None):
        """Remember selection without creating a project edit or dirtying it."""
        if self._states:
            self._states[self._index].selected_id = selected_id

    def mark_clean(self):
        """Call only after the current project has actually been saved."""
        if self._states:
            self._clean_token = self._states[self._index].token

    def record(self, project: Project, selected_id: str | None = None, description: str = "Edit", *,
               previous_selected_id: str | None = None):
        """Record a successful semantic change; a no-op preserves Redo.

        ``previous_selected_id`` can capture selection before an operation when
        the caller has already refreshed its selection to the resulting state.
        Alternatively call ``update_selection`` before the operation.
        """
        candidate = self._copy(project)
        if not self._states:
            self.reset(candidate, selected_id, clean=False)
            return True
        current = self._states[self._index]
        if previous_selected_id is not None:
            current.selected_id = previous_selected_id
        if candidate == current.project:
            current.selected_id = selected_id
            return False
        self._states = self._states[:self._index + 1]
        self._states.append(_State(candidate, selected_id, str(description).strip() or "Edit", self._next_token()))
        if len(self._states) > self.max_states:
            self._states = self._states[-self.max_states:]
        self._index = len(self._states) - 1
        return True

    def _peek(self, direction):
        offset = -1 if direction == "undo" else 1
        if not (self.can_undo if offset == -1 else self.can_redo):
            return None
        state = self._states[self._index + offset]
        operation = self._states[self._index].description if offset == -1 else state.description
        return HistoryTarget(self._copy(state.project), state.selected_id, operation,
                             state.token, self._states[self._index].token, direction)

    def peek_undo(self):
        return self._peek("undo")

    def peek_redo(self):
        return self._peek("redo")

    def accept(self, target: HistoryTarget):
        """Advance to an unchanged target after its exact rebuild succeeded."""
        if not isinstance(target, HistoryTarget) or not self._states:
            return False
        if target.from_token != self._states[self._index].token or target.direction not in ("undo", "redo"):
            return False
        offset = -1 if target.direction == "undo" else 1
        index = self._index + offset
        if not 0 <= index < len(self._states):
            return False
        state = self._states[index]
        if target.token != state.token or target.project != state.project:
            return False
        self._index = index
        return True
