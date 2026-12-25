"""YAML loading that refuses duplicate mapping keys (#466).

``yaml.safe_load`` accepts a mapping that states a key twice and keeps the last value, at exit 0
with no warning. YAML requires mapping keys to be unique, so the file is invalid YAML that
happened to be read. Every config and translation file is loaded through :func:`safe_load`, which
raises :class:`DuplicateKeyError` naming the key and both line numbers.

The loader subclasses libyaml's ``CSafeLoader`` when PyYAML provides it (#430), and the
pure-Python ``SafeLoader`` otherwise. Both build mappings through
``SafeConstructor.construct_mapping``, so the check runs under either.
"""

from __future__ import annotations

from collections.abc import Hashable
from typing import Any, TextIO

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

#: ``CSafeLoader`` when libyaml is available, otherwise the pure-Python loader (#430).
_BaseLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class DuplicateKeyError(yaml.YAMLError, ValueError):
    """A YAML mapping states the same key more than once (#466).

    Also a ``ValueError``, so a caller that refuses invalid config values catches it like one.
    """


class UniqueKeyLoader(_BaseLoader):  # type: ignore[misc, valid-type]
    """A safe YAML loader that refuses a repeated key in a mapping (#466).

    Only keys written in the mapping itself are checked. A key brought in by a YAML merge key
    (``<<: *anchor``) may be overridden by an explicit key without being called a duplicate.
    """

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        """Build a mapping, refusing any key the file states twice (#466).

        Args:
            node: Mapping node to construct.
            deep: Whether to construct nested objects eagerly.

        Returns:
            The constructed mapping.

        Raises:
            ConstructorError: If the node is not a mapping or a key is unhashable.
            DuplicateKeyError: If the file writes the same key twice in this mapping.
        """
        if not isinstance(node, MappingNode):
            raise ConstructorError(
                None, None, f"expected a mapping node, but found {node.id}", node.start_mark
            )
        seen: dict[Any, MappingNode] = {}
        for key_node, _value_node in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, Hashable):
                raise ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found unhashable key",
                    key_node.start_mark,
                )
            if key in seen:
                first = seen[key].start_mark.line + 1
                repeated = key_node.start_mark.line + 1
                raise DuplicateKeyError(
                    f"duplicate key {key!r}: first defined on line {first}, "
                    f"repeated on line {repeated}"
                )
            seen[key] = key_node
        mapping: dict[Any, Any] = super().construct_mapping(node, deep=deep)
        return mapping


def safe_load(stream: str | TextIO) -> Any:
    """Load one YAML document, refusing duplicate mapping keys (#466).

    Drop-in for ``yaml.safe_load``, apart from the duplicate-key check.

    Args:
        stream: YAML text, or a readable text stream such as an open file.

    Returns:
        The constructed Python object, or ``None`` for an empty document.

    Raises:
        DuplicateKeyError: If a mapping states the same key twice.
        yaml.YAMLError: If the document is not valid YAML.
    """
    return yaml.load(stream, Loader=UniqueKeyLoader)
