"""Every language has the same texts and placeholders."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

FOLDER = Path(__file__).parent.parent / "custom_components/aguasgo/translations"


def _texts(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        path = f"{prefix}/{key}"
        result.update(_texts(value, path) if isinstance(value, dict) else {path: value})
    return result


def _load(language: str) -> dict[str, str]:
    return _texts(json.loads((FOLDER / f"{language}.json").read_text(encoding="utf-8")))


@pytest.mark.parametrize("language", ["ca", "es"])
def test_same_texts(language: str) -> None:
    english, other = _load("en"), _load(language)
    assert english.keys() == other.keys()
    for path, text in english.items():
        assert other[path].strip()
        assert set(re.findall(r"{\w+}", text)) == set(re.findall(r"{\w+}", other[path])), path
