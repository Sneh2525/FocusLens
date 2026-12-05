"""
Groups content from different applications into one "work session"
until the user explicitly resets it (report Chapter 4.2, "Unify tasks").

Approach: keep a running centroid embedding for the current session.
All captures are kept in one continuous session — auto-splitting based
on similarity is intentionally disabled.  Call reset_session() to close
the active session and start a fresh one.
"""
import numpy as np

import database
from embeddings import embed, from_blob, to_blob


class TaskUnifier:
    def __init__(self):
        self.current_session_id = None
        self.current_centroid = None
        self.sample_count = 0
        self._restore_open_session()

    def _restore_open_session(self):
        """Survive restarts: pick up an already-open session if one exists."""
        open_session = database.get_latest_open_session()
        if open_session and open_session["centroid_embedding"] is not None:
            self.current_session_id = open_session["id"]
            self.current_centroid = from_blob(open_session["centroid_embedding"])
            self.sample_count = 1  # unknown exact count after restart; safe default

    def process_capture(self, capture: dict) -> int:
        """
        capture: {"app": ..., "title": ..., "text": ...}
        Returns the session_id this capture was assigned to.
        All captures are kept in one continuous session until reset_session()
        is called explicitly by the user.
        """
        text_for_embedding = f'{capture["app"]} | {capture["title"]} | {capture["text"]}'
        vec = embed(text_for_embedding)

        if self.current_centroid is None:
            # No active session — start one.
            self._start_new_session(vec)
        else:
            # Always stay in the current session; never auto-split.
            self._update_centroid(vec)

        return self.current_session_id

    def reset_session(self):
        """
        Close the active session and clear local state so the very next
        capture opens a brand-new session.  Call this when the user clicks
        'Reset session' in the UI.
        """
        if self.current_session_id is not None:
            database.close_session(self.current_session_id, summary=None)
        self.current_session_id = None
        self.current_centroid = None
        self.sample_count = 0

    def _start_new_session(self, vec: np.ndarray):
        self.current_centroid = vec
        self.sample_count = 1
        self.current_session_id = database.create_session(to_blob(vec))

    def _update_centroid(self, vec: np.ndarray):
        # Running average keeps the centroid representative of the whole session.
        self.sample_count += 1
        self.current_centroid = (
            (self.current_centroid * (self.sample_count - 1)) + vec
        ) / self.sample_count
        database.update_session_centroid(self.current_session_id, to_blob(self.current_centroid))
