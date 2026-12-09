"""Loads app-specific reactions and chooses one without immediate repeats."""

import json
import random
from pathlib import Path


class ReactionEngine:
    def __init__(self, config_path=None, rng=None):
        self.config_path = Path(config_path) if config_path else Path(__file__).with_name("reactions.json")
        self.rng = rng or random.Random()
        self.apps = self._load_config()
        self._last_reaction = {}

    def _load_config(self):
        with self.config_path.open("r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, dict):
            raise ValueError("reactions.json must contain a JSON object")
        return data

    def get_reaction(self, app_id):
        """Return a random reaction for a recognized app, or None if unknown."""
        app = self.apps.get(app_id)
        if app is None:
            return None

        jokes = app.get("jokes") or self.apps.get("default", {}).get("jokes", [])
        if not jokes:
            return None

        previous = self._last_reaction.get(app_id)
        choices = [joke for joke in jokes if joke != previous] or list(jokes)
        selected = self.rng.choice(choices)
        self._last_reaction[app_id] = selected
        return selected
