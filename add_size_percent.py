"""Switches the pet size options to 20% / 40% / 60% / 80% / 100%.

Run AFTER add_pet_size.py. Put this file next to main.py and run:

    python add_size_percent.py

It edits characters/animated_character.py, characters/studio.py and main.py
(backups are saved as *.bak3). Nothing is written if a spot doesn't match.
It also adds the pixel-size labels under each button, so add_size_labels.py
is NOT needed.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

NEW_SIZES = (
    "# Drawn size as a fraction of the character's original size (100% = original).\n"
    'PET_SIZES = {"20%": 0.2, "40%": 0.4, "60%": 0.6, "80%": 0.8, "100%": 1.0}'
)

# Only applied if add_size_labels.py was never run.
LABELS = [
    (
        "from characters.animated_character import try_load_character\n",
        "from characters.animated_character import try_load_character, PET_SIZES\n",
    ),
    (
        '            size_btn.setObjectName("segBtn")\n',
        '            size_btn.setObjectName("segBtn")\n'
        "            size_btn.setMinimumHeight(54)\n"
        '            size_btn.setToolTip(f"Show the pet at {size_name} size on your desktop")\n',
    ),
    (
        "    def set_size(self, name):",
        "    def show_size_dims(self, width, height):\n"
        '        """Put the real pixel size of each option under its name."""\n'
        "        for name, btn in self._size_btns.items():\n"
        "            if width and height:\n"
        "                scale = PET_SIZES[name]\n"
        '                btn.setText(f"{name}\\n{round(width * scale)} × {round(height * scale)}")\n'
        "            else:\n"
        "                btn.setText(name)\n\n"
        "    def set_size(self, name):",
    ),
    (
        '        self.select_btn.setText("Select")\n',
        '        self.select_btn.setText("Select")\n'
        "        self.show_size_dims(0, 0)\n",
    ),
    (
        '            self._message = error or "Preview unavailable"\n',
        '            self._message = error or "Preview unavailable"\n'
        "            self.show_size_dims(0, 0)\n",
    ),
    (
        "            self.character = character\n"
        "            self.select_btn.setEnabled(not is_active)\n",
        "            self.character = character\n"
        "            self.show_size_dims(character.pack.width, character.pack.height)\n"
        "            self.select_btn.setEnabled(not is_active)\n",
    ),
]

STUDIO = [
    (
        '        for size_name in ("Small", "Medium", "Large"):\n',
        "        for size_name in PET_SIZES:\n",
    ),
    (
        "            size_btn.setMinimumHeight(54)\n",
        "            size_btn.setMinimumHeight(54)\n"
        '            size_btn.setStyleSheet("padding: 4px 2px; font-size: 11px; border-radius: 12px;")\n',
    ),
    (
        'active_size="Medium"):',
        'active_size="100%"):',
    ),
    (
        'btn.setText(f"{name}\\n{round(width * scale)} × {round(height * scale)}")',
        'btn.setText(f"{name}\\n{round(width * scale)}×{round(height * scale)}")',
    ),
    (
        '        size_label = QLabel("★  Pet size")\n',
        '        size_label = QLabel("★  Pet size  (% of original)")\n',
    ),
]

MAIN = [
    (
        '            return name if name in PET_SIZES else "Medium"\n'
        "        except (OSError, ValueError, AttributeError):\n"
        '            return "Medium"\n',
        '            return name if name in PET_SIZES else "100%"\n'
        "        except (OSError, ValueError, AttributeError):\n"
        '            return "100%"\n',
    ),
]

MARKERS = {
    "animated_character.py": '"20%": 0.2',
    "studio.py": "for size_name in PET_SIZES:",
    "main.py": 'else "100%"',
}


def apply(text, edits, name):
    for i, (old, new) in enumerate(edits, 1):
        count = text.count(old)
        if count != 1:
            raise SystemExit(
                f"\nFAILED on {name}, edit #{i}: expected 1 match, found {count}.\n"
                f"Looking for:\n{old}\nNothing was changed. Send me this message."
            )
        text = text.replace(old, new, 1)
    return text


def main():
    jobs = [
        (ROOT / "characters" / "animated_character.py", None),
        (ROOT / "characters" / "studio.py", STUDIO),
        (ROOT / "main.py", MAIN),
    ]
    staged = []
    for path, edits in jobs:
        if not path.exists():
            raise SystemExit(f"Cannot find {path}. Put this script next to main.py.")
        text = path.read_text(encoding="utf-8")
        if MARKERS[path.name] in text:
            print(f"skip   {path.name}: already patched")
            continue
        if path.name == "studio.py":
            if "size_selected" not in text:
                raise SystemExit("Run add_pet_size.py first, then this script.")
            if "show_size_dims" not in text:
                text = apply(text, LABELS, path.name)
        if path.name == "animated_character.py":
            if "PET_SIZES" not in text:
                raise SystemExit("Run add_pet_size.py first, then this script.")
            new_text, n = re.subn(
                r"(?:^#[^\n]*size[^\n]*\n)?^PET_SIZES\s*=\s*\{[^}]*\}[ \t]*$",
                lambda _m: NEW_SIZES, text, count=1, flags=re.M | re.I)
            if n != 1:
                raise SystemExit("Could not find the PET_SIZES line in "
                                 "characters/animated_character.py. Send me that line.")
            staged.append((path, new_text))
            continue
        staged.append((path, apply(text, edits, path.name)))

    for path, text in staged:
        path.with_name(path.name + ".bak3").write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8")
        path.write_text(text, encoding="utf-8")
        print(f"patched {path.relative_to(ROOT)}  (backup: {path.name}.bak3)")
    print("\nDone. Stop the pet completely, then run main.py again.")


if __name__ == "__main__":
    sys.exit(main())
