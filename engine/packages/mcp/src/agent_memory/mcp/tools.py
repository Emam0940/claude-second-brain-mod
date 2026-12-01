"""The MCP tools. Each one collapses onto the same core call the CLI makes."""

from __future__ import annotations

import re

from agent_memory.core import library, timestamp
from agent_memory.core.errors import FieldError, ValidationError
from agent_memory.core.recall import Recall
from agent_memory.core.store import LEVEL_FULL, LEVELS, Store

TOOL_RECALL = "memory_recall"
TOOL_READ = "memory_read"
TOOL_RECORD = "memory_record"
TOOL_CORRECT = "memory_correct"
TOOL_SUPERSEDE = "memory_supersede"
TOOL_DELETE = "memory_delete"
TOOL_TRACE = "memory_trace"
TOOL_MERGE = "memory_merge"
TOOL_FEEDBACK = "memory_feedback"
TOOL_LIBRARY_LIST = "library_list"
TOOL_LIBRARY_RECALL = "library_recall"
TOOL_LIBRARY_CLUSTER_WIKI = "library_cluster_wiki"
TOOL_LIBRARY_READ = "library_read"

SOURCE_BOOK_NOTE = "source_book_note"
DELIVERY_MODE = "delivery_mode"
DELIVERY_MODES = ("inject", "birth_note")
_SOURCE_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,79}/[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
_SOURCE_SCHEMA = {
    "type": "string",
    "description": "<book-slug>/<note-slug> of the Library note this insight was distilled from",
}
_DELIVERY_SCHEMA = {
    "type": "string",
    "enum": list(DELIVERY_MODES),
    "description": "How the Lens delivers a book spark: inject into an existing note or birth a new one",
}


SCHEMAS: dict[str, dict[str, object]] = {
    TOOL_RECALL: {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "scope": {"type": "string"},
            "as_of": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1},
        },
        "required": ["query"],
    },
    TOOL_READ: {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "level": {"type": "string", "enum": list(LEVELS)},
        },
        "required": ["name"],
    },
    TOOL_RECORD: {
        "type": "object",
        "properties": {
            "abstract": {"type": "string"},
            "type": {"type": "string"},
            "fields": {"type": "object", "additionalProperties": {"type": "string"}},
            "body": {"type": "string"},
            "name": {"type": "string"},
            "create_group": {"type": "boolean"},
            "links": {"type": "array", "items": {"type": "string"}},
            "provenance": {"type": "array", "items": {"type": "string"}},
            "supersedes": {"type": "string"},
            SOURCE_BOOK_NOTE: _SOURCE_SCHEMA,
            DELIVERY_MODE: _DELIVERY_SCHEMA,
        },
        "required": ["abstract", "type"],
    },
    TOOL_CORRECT: {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "abstract": {"type": "string"},
            "body": {"type": "string"},
            "supersede_with": {"type": "string"},
            "links": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Replace all links; empty list removes all links",
            },
            "provenance": {"type": "array", "items": {"type": "string"}},
            SOURCE_BOOK_NOTE: _SOURCE_SCHEMA,
            DELIVERY_MODE: _DELIVERY_SCHEMA,
        },
        "required": ["name"],
    },
    TOOL_SUPERSEDE: {
        "type": "object",
        "properties": {
            "old": {"type": "string"},
            "new": {"type": "string"},
            SOURCE_BOOK_NOTE: _SOURCE_SCHEMA,
            DELIVERY_MODE: _DELIVERY_SCHEMA,
        },
        "required": ["old", "new"],
    },
    TOOL_DELETE: {
        "type": "object", "properties": {"name": {"type": "string"}},
        "required": ["name"],
    },
    TOOL_TRACE: {
        "type": "object",
        "properties": {"name": {"type": "string"}, "pointer": {"type": "string"}},
        "required": ["name"],
    },
    TOOL_MERGE: {
        "type": "object",
        "properties": {
            "names": {"type": "array", "items": {"type": "string"}},
            "name": {"type": "string"},
            "abstract": {"type": "string"},
            "body": {"type": "string"},
        },
        "required": ["names", "abstract", "body"],
    },
    TOOL_FEEDBACK: {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "direction": {"type": "string", "enum": ["boost", "penalize"]},
        },
        "required": ["name", "direction"],
    },
    TOOL_LIBRARY_LIST: {"type": "object", "properties": {}},
    TOOL_LIBRARY_RECALL: {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "book": {"type": "string", "description": "Optional: search only this book (slug or title)"},
            "cluster": {"type": "string", "description": "Optional: search the books whose primary or secondary cluster this is"},
            "limit": {"type": "integer", "minimum": 1},
        },
        "required": ["query"],
    },
    TOOL_LIBRARY_CLUSTER_WIKI: {
        "type": "object",
        "properties": {"cluster": {"type": "string"}},
        "required": ["cluster"],
    },
    TOOL_LIBRARY_READ: {
        "type": "object",
        "properties": {
            "book": {"type": "string"},
            "note": {"type": "string", "description": "Note slug or title; book-index by default"},
        },
        "required": ["book"],
    },
}

DESCRIPTIONS = {
    TOOL_RECALL: "Search the memory store and return an L0 list of candidates.",
    TOOL_READ: "Read one memory at a chosen level of detail.",
    TOOL_RECORD: "Write one memory into the store.",
    TOOL_CORRECT: "Update a memory in place, or supersede it with a newer one.",
    TOOL_SUPERSEDE: "End an old memory's validity in favor of an existing active memory.",
    TOOL_DELETE: "End a named memory's validity while retaining historical evidence.",
    TOOL_TRACE: "Read only the archived messages cited by a named memory.",
    TOOL_MERGE: "Combine named active memories atomically and retain their history.",
    TOOL_FEEDBACK: "Raise or lower a memory's weight explicitly.",
    TOOL_LIBRARY_LIST: "List the Library's book networks (kept apart from personal memory).",
    TOOL_LIBRARY_RECALL: (
        "Search the Library: every book by default, or one book, or one cluster (primary or "
        "secondary). Call it first for any question that touches a Library book or cluster, even "
        "for books you already know, because the notes hold the user's own rules. Pass 3 to 5 "
        "English keywords, since the books are in English. Returns L0 abstracts and L1 actionable "
        "blueprints of the best concept notes, each with its book and cluster. Pass a hit's "
        "source_book_note when saving an insight from it."
    ),
    TOOL_LIBRARY_CLUSTER_WIKI: (
        "Read a cluster's generated Cluster Wiki: its books, cross-domain related books and keywords. "
        "For broad questions about which books cover a domain."
    ),
    TOOL_LIBRARY_READ: "Read one note of a Library book in full; book-index gives the book's curriculum.",
}


def catalogue() -> list[dict[str, object]]:
    return [
        {"name": name, "description": DESCRIPTIONS[name], "inputSchema": SCHEMAS[name]}
        for name in SCHEMAS
    ]


def dispatch(store: Store, tool: str, arguments: dict[str, object]) -> dict[str, object]:
    if tool not in SCHEMAS:
        raise ValidationError([FieldError("tool", f"unknown tool: {tool}")])
    _require(tool, arguments)
    handler = _HANDLERS[tool]
    return handler(store, arguments)


def _require(tool: str, arguments: dict[str, object]) -> None:
    if "links" in arguments and (
        not isinstance(arguments["links"], list)
        or not all(isinstance(item, str) for item in arguments["links"])
    ):
        raise ValidationError([FieldError("links", "must be an array of memory names")])
    if "names" in arguments and (
        not isinstance(arguments["names"], list)
        or not all(isinstance(item, str) for item in arguments["names"])
    ):
        raise ValidationError([FieldError("names", "must be an array of memory names")])
    if "provenance" in arguments and (
        not isinstance(arguments["provenance"], list)
        or not all(isinstance(item, str) for item in arguments["provenance"])
    ):
        raise ValidationError([FieldError("provenance", "must be an array of references")])
    schema = SCHEMAS[tool]
    properties = schema.get("properties")
    for field, value in arguments.items():
        rules = properties.get(field) if isinstance(properties, dict) else None
        if not isinstance(rules, dict):
            continue
        kind = rules.get("type")
        valid = {
            "string": isinstance(value, str),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "boolean": isinstance(value, bool),
            "object": isinstance(value, dict),
            "array": isinstance(value, list),
        }.get(str(kind), True)
        if not valid:
            raise ValidationError([FieldError(field, f"must be a {kind}")])
        if (
            isinstance(value, dict)
            and rules.get("additionalProperties") == {"type": "string"}
            and not all(
                isinstance(key, str) and isinstance(item, str) for key, item in value.items()
            )
        ):
            raise ValidationError([FieldError(field, "must map strings to strings")])
        minimum = rules.get("minimum")
        if isinstance(minimum, int) and isinstance(value, int) and value < minimum:
            raise ValidationError([FieldError(field, f"must be at least {minimum}")])
    required = schema.get("required")
    missing = [
        field
        for field in (required if isinstance(required, list) else [])
        if not str(arguments.get(field, "")).strip()
    ]
    if missing:
        raise ValidationError([FieldError(field, "required") for field in missing])
    source = arguments.get(SOURCE_BOOK_NOTE)
    if source is not None and not (isinstance(source, str) and _SOURCE_PATTERN.fullmatch(source)):
        raise ValidationError([FieldError(SOURCE_BOOK_NOTE, "must be <book-slug>/<note-slug>")])
    properties = schema.get("properties")
    unknown = set(arguments) - set(properties if isinstance(properties, dict) else {})
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValidationError([FieldError("arguments", f"unknown field: {names}")])
    for field, rules in (properties if isinstance(properties, dict) else {}).items():
        allowed = rules.get("enum") if isinstance(rules, dict) else None
        value = arguments.get(field)
        if allowed and value is not None and value not in allowed:
            raise ValidationError([FieldError(field, f"must be one of {', '.join(allowed)}")])


def _recall(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    as_of = _optional(arguments, "as_of")
    if as_of is not None and not timestamp.is_valid(as_of):
        raise ValidationError(
            [FieldError("as_of", "must be an ISO-8601 date or a date-time with a time zone")]
        )
    hits = Recall(store).recall(
        str(arguments["query"]),
        scope=_optional(arguments, "scope"),
        as_of=as_of,
        limit=int(str(arguments["limit"])) if arguments.get("limit") else None,
    )
    return {
        "query": str(arguments["query"]),
        "recall_fingerprint": store.config.recall_fingerprint(),
        "hits": [hit.as_dict() for hit in hits],
    }


def _read(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    result = store.read(str(arguments["name"]), level=str(arguments.get("level") or LEVEL_FULL))
    return {
        "name": result.record.name,
        "level": result.level,
        "abstract": result.record.abstract,
        "path": str(result.record.path),
        "outline": list(result.outline),
        "text": result.text,
        "provenance": list(result.record.provenance),
    }


def _record(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    written = store.record(
        abstract=str(arguments["abstract"]),
        type=str(arguments["type"]),
        fields=_string_map(arguments.get("fields")),
        body=str(arguments.get("body") or ""),
        name=_optional(arguments, "name"),
        create_group=bool(arguments.get("create_group")),
        links=_string_list(arguments.get("links")),
        provenance=_string_list(arguments.get("provenance")) + _source_excerpt(arguments),
        supersedes=_optional(arguments, "supersedes"),
    )
    return {"name": written.name, "path": str(written.path), "updated": written.updated}


def _correct(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    corrected = store.correct(
        str(arguments["name"]),
        abstract=_optional(arguments, "abstract"),
        body=_optional(arguments, "body"),
        supersede_with=_optional(arguments, "supersede_with"),
        links=_string_list(arguments["links"]) if "links" in arguments else None,
        provenance=(
            _string_list(arguments.get("provenance")) + _source_excerpt(arguments)
            if "provenance" in arguments or SOURCE_BOOK_NOTE in arguments
            else None
        ),
    )
    return {
        "name": corrected.name,
        "superseded_by": corrected.superseded_by,
        "updated": corrected.updated,
    }


def _feedback(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    step = store.config.weight.boost_step
    delta = step if arguments["direction"] == "boost" else -step
    updated = store.feedback(str(arguments["name"]), delta)
    return {"name": updated.name, "weight": updated.weight}


def _supersede(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    replaced = store.supersede(str(arguments["old"]), str(arguments["new"]))
    return {"name": replaced.name, "superseded_by": replaced.superseded_by,
            "invalid_at": replaced.invalid_at}


def _delete(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    removed = store.delete(str(arguments["name"]))
    return {"name": removed.name, "status": removed.status, "invalid_at": removed.invalid_at}


def _trace(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    return store.trace_evidence(str(arguments["name"]), _optional(arguments, "pointer")).as_dict()


def _merge(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    merged = store.merge(
        _string_list(arguments["names"]), str(arguments["abstract"]),
        str(arguments["body"]), name=_optional(arguments, "name"),
    )
    return {"name": merged.name, "path": str(merged.path),
            "sources": _string_list(arguments["names"])}


def _library_list(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    return {"books": library.books(store.root)}


def _library_recall(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    try:
        return library.recall(
            store.root, _optional(arguments, "book"), str(arguments["query"]),
            limit=int(str(arguments["limit"])) if arguments.get("limit") else library.RECALL_LIMIT,
            cluster=_optional(arguments, "cluster"),
        )
    except LookupError as error:
        field = "book" if arguments.get("book") else "cluster"
        raise ValidationError([FieldError(field, str(error))]) from None


def _library_cluster_wiki(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    try:
        return library.cluster_wiki(store.root, str(arguments["cluster"]))
    except LookupError as error:
        raise ValidationError([FieldError("cluster", str(error))]) from None


def _library_read(store: Store, arguments: dict[str, object]) -> dict[str, object]:
    try:
        return library.read_note(store.root, str(arguments["book"]), _optional(arguments, "note") or library.HUB_NOTE)
    except LookupError as error:
        raise ValidationError([FieldError("note" if "no note" in str(error) else "book", str(error))]) from None


def _source_excerpt(arguments: dict[str, object]) -> list[str]:
    source = arguments.get(SOURCE_BOOK_NOTE)
    return [f"Distilled from Library note books/{source}.md"] if isinstance(source, str) else []


def _optional(arguments: dict[str, object], key: str) -> str | None:
    value = arguments.get(key)
    return str(value) if value is not None and str(value) != "" else None


def _string_map(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(key): str(item) for key, item in value.items()}


def _string_list(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


_HANDLERS = {
    TOOL_RECALL: _recall,
    TOOL_READ: _read,
    TOOL_RECORD: _record,
    TOOL_CORRECT: _correct,
    TOOL_SUPERSEDE: _supersede,
    TOOL_DELETE: _delete,
    TOOL_TRACE: _trace,
    TOOL_MERGE: _merge,
    TOOL_FEEDBACK: _feedback,
    TOOL_LIBRARY_LIST: _library_list,
    TOOL_LIBRARY_RECALL: _library_recall,
    TOOL_LIBRARY_CLUSTER_WIKI: _library_cluster_wiki,
    TOOL_LIBRARY_READ: _library_read,
}
