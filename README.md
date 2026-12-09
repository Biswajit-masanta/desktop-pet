# desktop-pet

A lightweight, funny animated desktop pet for Windows and Linux (PySide6).
Right-click the pet → **Character Studio…** to turn a sprite sheet into a pet.

## Project layout

```
desktop-pet/
├── main.py                  The pet window: movement, physics, tricks, drawing
├── characters/              Everything about WHAT the pet looks like
│   ├── animator.py          Plays one clip (frame timing, loop / one-shot / still)
│   ├── pack.py              Reads a character pack (manifest.json + frames)
│   ├── animated_character.py   The interface main.py uses; maps states -> clips
│   ├── sprite_import.py     Sprite-sheet analysis, mapping, staging, saving
│   ├── mapping_dialog.py    "What does each animation show?" dialog
│   ├── studio.py            Character Studio window (import -> map -> apply)
│   └── tiny_cat/            Bundled character pack
├── assets/
│   ├── characters/cat.png
│   └── sprite_sheets/anime_girl.png    Sample sheet for trying Character Studio
└── tests/
    ├── conftest.py
    ├── test_characters.py       pack / state mapping / playback / importer
    ├── test_integration.py      Character Studio flow + main.py behaviour
    ├── test_tiny_cat.py         Bundled Tiny Cat must keep working unchanged
    └── legacy/                  Older standalone test scripts
```

How the pieces connect:

```
main.py ──► AnimatedCharacter ──► CharacterPack ──► manifest.json + frames
   │             └─► Animator
   └─► CharacterStudioDialog ──► sprite_import (analyze → apply_mapping → stage → commit)
                    └─► AnimationMappingDialog
```

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python3 main.py
```

## Tests

```bash
python -m pytest                                  # main suite (headless)
# legacy scripts: run from the project root with the root on PYTHONPATH
PYTHONPATH=. python tests/legacy/test_variable_frames.py      # Windows: set PYTHONPATH=. first
PYTHONPATH=. python tests/legacy/test_spritesheet.py
PYTHONPATH=. python tests/legacy/test_animated_character.py --no-window
```

## Character packs

A pack is a folder with `manifest.json`. Existing manifests keep working.
Optional keys added by Character Studio:

* `"facing": "left" | "right"` on a pack or on one animation: which way the
  artwork looks un-mirrored. Without it the pet uses `SPRITE_FACES_RIGHT`
  in `main.py` (Tiny Cat's head points left).
* `"states"` maps what the pet is doing to animations:
  `idle`, `wandering`, `falling`, `dragging`, plus the roles `walk`, `run`,
  `jump_up`, `fall`, `hurt`. A role nobody assigned falls back to idle.
* `"mapping"` remembers the person's role choices (for re-editing).

## Importing a sprite sheet

1. Right-click the pet → **Character Studio…** → **Import Sprite Sheet**.
2. Watch the detected animations in the preview.
3. Click **Choose Animations…** and say what each one shows (at least Idle)
   and which way walk/run looks. Nothing is guessed from the image.
4. **Apply Character**. If anything fails, your current pet is kept.
A lightweight, funny animated desktop pet for Windows and Linux
