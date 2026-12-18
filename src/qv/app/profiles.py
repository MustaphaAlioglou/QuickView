"""Portable preferences. Only applying the Settings dialog changes the running app."""

import json
import os
import re
from pathlib import Path

from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QKeySequenceEdit,
    QLineEdit,
    QPushButton,
    QSpinBox,
)

from qv.desktop import config
from qv.preview import developer
from qv.preview.file_tools import LABELS, publish_copy

PRESETS = {
    "Default": {},
    "Developer": {
        "code_minimap": "on",
        "code_wrap": "off",
        "code_sticky": "on",
        "folder_mode": "tree",
        "show_hidden": "on",
        "metadata": "badges",
    },
    "Photographer": {
        "folder_mode": "auto",
        "folder_zoom": 150,
        "image_filmstrip": 1,
        "image_metadata": 1,
        "image_background": "checker",
        "folder_preview": "on",
    },
    "Media": {
        "media_artwork": "on",
        "media_subtitles": "on",
        "folder_mode": "filmstrip",
        "artwork_blur": 18,
    },
    "Reader": {
        "reading_mode": "on",
        "reading_position": "on",
        "book_theme": "sepia",
        "media_autoplay": "off",
    },
    "Minimal": {
        "inspector_open": "off",
        "metadata": "hidden",
        "density": "compact",
        "panel_shadow": "off",
        "show_icons": "off",
    },
    "Private": {
        "privacy_mode": "on",
        "preload": "off",
        "preview_cache": "off",
        "notes_links": "off",
        "folder_remember": "off",
        "project_preview": "off",
        "creative_projects": "off",
        "hover_previews": "off",
    },
}
DESCRIPTIONS = {
    "Default": "Restore the built-in defaults for portable settings.",
    "Developer": "Browse hidden files in a tree. Keep the current scope visible alongside a code minimap.",
    "Photographer": "Browse large thumbnails with a selection preview, camera details and a filmstrip.",
    "Media": "Show album artwork, embedded subtitles and a filmstrip for media folders.",
    "Reader": "Hide document controls, remember your place for this session and use sepia for ebooks.",
    "Minimal": "Use compact spacing with the inspector, metadata, format icons and panel shadow hidden.",
    "Private": "Turn off history, preview caching, logging, image preloading and project integrations.",
}
# A portable profile cannot change local trust, file exclusions or run a command.
LOCAL = {"trusted_projects", "sensitive_files", "markdown_remote"}


def snapshot(dialog):
    return {
        k: v for k, v in (dialog.values | dialog.changes()).items() if k not in LOCAL
    }


def write(path, values):
    publish_copy(
        path, (json.dumps(values, ensure_ascii=False, indent=2) + "\n").encode()
    )


def read(path):
    if not Path(path).is_file():
        raise ValueError("Select a profile file.")
    try:
        with open(path, "rb") as source:
            raw = source.read(262145)
        values = json.loads(raw)
    except RecursionError as error:
        raise ValueError("Invalid profile.") from error
    if len(raw) > 262144 or not isinstance(values, dict) or not values:
        raise ValueError("Choose a Quick View profile up to 256 KiB.")
    for key, value in values.items():
        if key in LOCAL or key not in config._SETTINGS:
            raise ValueError("Unknown or local-only preference.")
        _, kind, _, _, low, high = config._SETTINGS[key]
        if type(value) is not kind or (kind is int and not low <= value <= high):
            raise ValueError(f"Invalid value for {key}.")
        if kind is int:
            continue
        limits = {
            "reader_rules": 4096,
            "view_rules": 4096,
            "markdown_css": 8192,
            "code_profiles": 16384,
        }
        if any(ord(c) < 32 for c in value) or len(
            value.encode("utf-16-le")
        ) // 2 > limits.get(key, 65536):
            raise ValueError(f"Invalid value for {key}.")
        if key == "code_profiles":
            clean = developer.profiles(value)
            if (not clean and value != "{}") or clean != json.loads(value):
                raise ValueError("Invalid language overrides.")
        custom_theme = key in ("panel_theme", "shiki_theme") and re.fullmatch(
            r"vs-[a-zA-Z0-9_-]+", value
        )
        if (
            key in config._CHOICES
            and value not in config._CHOICES[key]
            and not custom_theme
        ):
            raise ValueError(f"Unknown option for {key}.")
        if key in ("reader_rules", "view_rules"):
            config.rules(value, readers=key == "reader_rules")
        if key == "accent" and value != "system" and not QColor(value).isValid():
            raise ValueError("Invalid accent.")
    return values


def set_field(widget, value):
    if isinstance(widget, QSpinBox):
        widget.setValue(value)
    elif isinstance(widget, QCheckBox):
        widget.setChecked(value in ("on", 1))
    elif isinstance(widget, QKeySequenceEdit):
        widget.setKeySequence(QKeySequence(value))
    elif isinstance(widget, QLineEdit):
        widget.setText(value)
    else:
        index = widget.findData(value)
        if index < 0 and isinstance(widget, QComboBox):
            widget.addItem(str(value), value)
            index = widget.count() - 1
        widget.setCurrentIndex(index)


def stage(dialog, values):
    for key, value in values.items():
        if (
            key in LOCAL
            or key not in config._SETTINGS
            or config._SETTINGS[key][3] in os.environ
        ):
            continue
        if key in dialog.fields:
            field = dialog.fields[key]
            if key == "code_profiles" and field.findData(value) < 0:
                field.addItem(", ".join(sorted(developer.profiles(value))), value)
            set_field(field, value)
        elif key == "craft_disabled":
            for name, box in dialog.integrations.items():
                box.setChecked(name not in value.split("|"))
    if dialog.action_list.isEnabled() and (
        "action_order" in values or "disabled_actions" in values
    ):
        order = values.get("action_order", dialog.values["action_order"]).split("|")
        names = list(
            dict.fromkeys([name for name in order if name in LABELS] + list(LABELS))
        )
        dialog.populate_actions(
            names,
            values.get("disabled_actions", dialog.values["disabled_actions"]).split(
                "|"
            ),
        )
    dialog.check_privacy()
    dialog.update_pending()


def page(dialog, note):
    layout = dialog.page("Profiles", "profiles", "Settings Profiles")
    layout.addWidget(
        note(
            "Choose a preset or a saved copy. Load stages its settings for review. Apply activates them."
        )
    )
    picker = dialog.profiles = QComboBox()
    picker.setAccessibleName("Settings Profile")
    picker.addItems(list(PRESETS))
    folder = Path(config.CONFIG_FILE).parent / "profiles"
    for path in sorted(folder.glob("*.json")):
        if path.stem not in PRESETS and not path.is_symlink():
            picker.addItem(path.stem, path)
    layout.addWidget(picker)
    description = note("")
    layout.addWidget(description)

    def describe():
        description.setText(
            DESCRIPTIONS.get(
                picker.currentText(), "Saved preferences from this device."
            )
        )

    picker.currentTextChanged.connect(describe)
    describe()

    def load():
        path = picker.currentData()
        if path:
            values = read(path)
        else:
            values = {
                key: spec[2]
                for key, spec in config._SETTINGS.items()
                if key not in LOCAL
            }
            values.update(PRESETS[picker.currentText()])
        stage(dialog, values)

    def duplicate():
        name, ok = QInputDialog.getText(
            dialog, "Duplicate Profile", "Name for Current Settings"
        )
        if not ok:
            return
        name = name.strip()
        if not re.fullmatch(r"[\w -]{1,64}", name) or picker.findText(name) >= 0:
            raise ValueError(
                "Choose a unique name using letters, numbers, spaces, underscores or dashes."
            )
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / (name + ".json")
        write(path, snapshot(dialog))
        picker.addItem(name, path)
        picker.setCurrentIndex(picker.count() - 1)

    def export():
        path, _ = QFileDialog.getSaveFileName(
            dialog,
            "Export Profile",
            "Quick View.json",
            "Profiles (*.json)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            write(path, snapshot(dialog))

    def restore():
        path, _ = QFileDialog.getOpenFileName(
            dialog, "Import Profile", "", "Profiles (*.json)"
        )
        if path:
            stage(dialog, read(path))

    row = QHBoxLayout()
    layout.addLayout(row)

    def run(action):
        try:
            action()
        except (OSError, ValueError) as exc:
            dialog.status.setText(str(exc)[:150])

    for title, action in [
        ("Load", load),
        ("Duplicate", duplicate),
        ("Import", restore),
        ("Export", export),
    ]:
        button = QPushButton(title)
        button.clicked.connect(lambda _, f=action: run(f))
        row.addWidget(button)
        if action is load:
            dialog.load_profile = button
            button.setObjectName("primary")
    layout.addWidget(
        note(
            "Duplicate and Export save current choices immediately. Import stages a file. Trusted paths, protected filenames, remote images, installed themes and desktop integrations stay local."
        )
    )
    dialog.section(layout, "Test Preview")
    dialog.samples_row(layout)
