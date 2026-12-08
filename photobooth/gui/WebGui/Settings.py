#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# Photobooth - a flexible photo booth software
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""The settings form of the web GUI, generated from defaults.cfg.

Every key in defaults.cfg becomes a field: the comment above it is the
description, the default value decides the kind of input. A new option
therefore shows up in the form as soon as it is added to defaults.cfg,
without touching this file. Only what cannot be read from the default -
the possible values of a choice, sensible limits - is listed below.
"""

import os

from ... import camera, printer
from .. import modules as gui_modules

DEFAULTS_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "defaults.cfg")

# Order and titles of the sections in the form. Sections missing here are
# appended at the end under their own name.
SECTIONS = (
    ("Photobooth", "Ablauf"),
    ("Picture", "Bild"),
    ("Camera", "Kamera"),
    ("Printer", "Drucker"),
    ("Audio", "Ton"),
    ("Gui", "Oberfläche"),
    ("Storage", "Speicherort"),
    ("GIF", "Boomerang"),
    ("Mailer", "E-Mail"),
    ("UploadWebdav", "WebDAV-Upload"),
    ("Gpio", "GPIO"),
)

CHOICES = {
    ("Gui", "module"): [name for name, _, _ in gui_modules],
    # Qt5Gui.styles, without importing Qt.
    ("Gui", "style"): ["default", "Pastel"],
    ("Camera", "module"): [name for name, _, _ in camera.modules],
    ("Camera", "rotation"): ["0", "90", "180", "270"],
    ("Printer", "module"): [name for name, _, _ in printer.modules],
}

# (min, max, step) for numbers; numbers not listed here must not be negative.
LIMITS = {
    ("Audio", "volume"): (0, 1, 0.05),
    ("Picture", "num_x"): (1, None, 1),
    ("Picture", "num_y"): (1, None, 1),
    ("GIF", "num_frames"): (1, None, 1),
    ("GIF", "use_nth_capture"): (1, None, 1),
    ("Printer", "num_prints"): (1, None, 1),
    ("Gui", "web_port"): (1, 65535, 1),
    ("Mailer", "port"): (1, 65535, 1),
}

INT_LISTS = {("Picture", "skip")}


def read_defaults(filename=DEFAULTS_FILE):
    """The sections of defaults.cfg as [(section, [(key, default, comment)])].

    configparser drops comments, so the file is read line by line.
    """
    sections = []
    comment = []
    with open(filename, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                comment = []
            elif line.startswith(("#", ";")):
                comment.append(line.lstrip("#;").strip())
            elif line.startswith("[") and line.endswith("]"):
                sections.append((line[1:-1], []))
                comment = []
            elif "=" in line and sections:
                key, value = (part.strip() for part in line.split("=", 1))
                sections[-1][1].append((key, value, " ".join(comment)))
                comment = []
    return sections


def _kind(section, key, default):
    if (section, key) in CHOICES:
        return "choice"
    if (section, key) in INT_LISTS:
        return "intlist"
    if key == "password":
        return "password"
    if default in ("True", "False"):
        return "bool"
    try:
        int(default)
        return "int"
    except ValueError:
        pass
    try:
        float(default)
        return "float"
    except ValueError:
        return "text"


def _fields(defaults_file):
    """All fields as [(section, title, [field])], fields without values."""
    order = {name: i for i, (name, _) in enumerate(SECTIONS)}
    titles = dict(SECTIONS)
    sections = sorted(
        read_defaults(defaults_file), key=lambda s: order.get(s[0], len(order))
    )

    result = []
    for section, entries in sections:
        fields = []
        for key, default, comment in entries:
            field = {
                "key": key,
                "type": _kind(section, key, default),
                "description": comment,
                "default": default,
            }
            if field["type"] == "choice":
                field["choices"] = CHOICES[(section, key)]
            if field["type"] in ("int", "float"):
                low, high, step = LIMITS.get(
                    (section, key), (0, None, 1 if field["type"] == "int" else "any")
                )
                field.update(min=low, max=high, step=step)
            fields.append(field)
        result.append((section, titles.get(section, section), fields))
    return result


def schema(config, defaults_file=DEFAULTS_FILE):
    """The form as JSON-serialisable sections, filled with the current values.

    Passwords are not sent to the browser, only whether one is set.
    """
    result = []
    for section, title, fields in _fields(defaults_file):
        for field in fields:
            value = config.get(section, field["key"])
            if field["type"] == "password":
                field["value"] = ""
                field["default"] = ""
                field["is_set"] = bool(value)
            elif field["type"] == "bool":
                field["value"] = value.strip().lower() in ("true", "yes", "on", "1")
                field["default"] = field["default"] == "True"
            else:
                field["value"] = value
        result.append({"name": section, "title": title, "fields": fields})
    return result


def apply(config, values, defaults_file=DEFAULTS_FILE):
    """Check the values sent by the form and store them in ``config``.

    :param values: ``{section: {key: value}}``
    :returns: ``{"Section.key": message}`` for every invalid value. Nothing
        is changed unless all values are valid. Keys missing in ``values``
        keep their current value, as does an empty password.
    """
    if not isinstance(values, dict):
        return {"": "Ungültige Daten"}

    known = {
        (section, field["key"]): field
        for section, _, fields in _fields(defaults_file)
        for field in fields
    }

    errors = {}
    changes = []
    for section, entries in values.items():
        if not isinstance(entries, dict):
            errors[section] = "Ungültige Daten"
            continue
        for key, value in entries.items():
            name = "{}.{}".format(section, key)
            field = known.get((section, key))
            if field is None:
                errors[name] = "Unbekannte Einstellung"
                continue
            try:
                text = _convert(field, value)
            except ValueError as e:
                errors[name] = str(e)
                continue
            if text is not None:
                changes.append((section, key, text))

    if not errors:
        for section, key, text in changes:
            config.set(section, key, text)
    return errors


def _convert(field, value):
    """The value as it is written to the config file, None to keep it."""
    kind = field["type"]

    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("Ja oder Nein erwartet")
        return str(value)

    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError("Ungültiger Wert")
    text = str(value).strip()
    if "\n" in text or "\r" in text:
        raise ValueError("Nur eine Zeile erlaubt")

    if kind == "password":
        return text or None

    if kind == "choice":
        if text not in field["choices"]:
            raise ValueError("Keine der möglichen Optionen")
        return text

    if kind == "intlist":
        parts = [part.strip() for part in text.split(",") if part.strip()]
        try:
            numbers = [int(part) for part in parts]
        except ValueError:
            raise ValueError("Ganze Zahlen mit Komma getrennt, z.B. 2,3")
        return ",".join(str(n) for n in numbers)

    if kind in ("int", "float"):
        try:
            number = int(text) if kind == "int" else float(text)
        except ValueError:
            raise ValueError(
                "Ganze Zahl erwartet" if kind == "int" else "Zahl erwartet"
            )
        if field["min"] is not None and number < field["min"]:
            raise ValueError("Mindestens {}".format(field["min"]))
        if field["max"] is not None and number > field["max"]:
            raise ValueError("Höchstens {}".format(field["max"]))
        return str(number)

    return text
