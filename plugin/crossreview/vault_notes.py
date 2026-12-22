"""Read and edit a conservative, lossless subset of YAML frontmatter.

Callers validate wire arguments and check the file's expected digest before
rendering. Creation and reactivation require independently supplied evidence.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re

from .contracts import Blocked, Json


@dataclass
class Note:
    fields: Json
    body: str
    raw: bytes
    spans: dict[str, tuple[int, int]]
    body_offset: int
    closing_offset: int
    newline: str


def _require(condition):
    if not condition:
        raise Blocked("unclassified")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _scalar(value):
    value = value.strip()
    _require(bool(value))
    if value[0] in '"[{':
        try:
            parsed = json.loads(value, object_pairs_hook=_unique_pairs,
                                parse_constant=lambda _: _require(False))
            _require(not (isinstance(parsed, dict) and any(isinstance(item, (list, dict)) for item in parsed.values()))
                     and not (isinstance(parsed, list) and any(isinstance(item, (list, dict)) for item in parsed)))
            # Escaped lone surrogates survive JSON decoding but cannot be listed as UTF-8.
            items = (*parsed.keys(), *parsed.values()) if isinstance(parsed, dict) else (
                parsed if isinstance(parsed, list) else [parsed])
            for item in items:
                if isinstance(item, str):
                    item.encode("utf-8")
            return parsed
        except (ValueError, TypeError, RecursionError) as exc:
            raise Blocked("unclassified") from exc
    _require(not value.startswith(("-", "?", ":", "!", "&", "*", "|", ">", "@", "`", "'", "%", "#"))
             and not re.search(r":(?:\s|$)|\s#|[\[\]{}]", value))
    if value in ("true", "false", "null"):
        return json.loads(value)
    _require(value.casefold() not in ("true", "false", "null", "~", "yes", "no", "on", "off",
                                      ".inf", "+.inf", "-.inf", ".nan"))
    _require(not re.fullmatch(
        r"[+-]?(?:0[xob][0-9a-f_]+|[0-9_]+(?::[0-9_]+)+(?:\.[0-9_]*)?|"
        r"(?:[0-9_]+(?:\.[0-9_]*)?|\.[0-9_]+)(?:e[+-]?[0-9_]+)?)",
        value, re.IGNORECASE))
    return value


def parse_note(raw: bytes) -> Note:
    try:
        source = raw.decode("utf-8")
    except UnicodeError as exc:
        raise Blocked("unclassified") from exc
    _require("\x00" not in source)
    lines = source.splitlines(keepends=True)
    _require(bool(lines) and lines[0] in ("---\n", "---\r\n"))
    newline = lines[0][3:]
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode("utf-8")))
    fields = {}
    spans = {}
    index = 1
    while index < len(lines) and lines[index].rstrip("\r\n") != "---":
        start = index
        line = lines[index].rstrip("\r\n")
        index += 1
        if not line.strip() or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*):(?: +(.+))?", line)
        _require(match is not None)
        key, value = match.groups()
        _require(key not in fields)
        if value is not None:
            fields[key] = _scalar(value)
        elif key in ("tags", "generated"):
            block = []
            while index < len(lines):
                child = lines[index].rstrip("\r\n")
                if not child.startswith(" ") and not (key == "tags" and child.startswith("- ")):
                    break
                block.append(child)
                index += 1
            _require(bool(block))
            _require(len({len(child) - len(child.lstrip(" ")) for child in block}) == 1)
            if key == "tags":
                items = [re.fullmatch(r" *- (.+)", child) for child in block]
                _require(all(items))
                fields[key] = [_scalar(item[1]) for item in items]
            else:
                pairs = [re.fullmatch(r" +([a-z]+): (.+)", child) for child in block]
                _require(all(pairs))
                fields[key] = _unique_pairs([(item[1], _scalar(item[2])) for item in pairs])
        else:
            raise Blocked("unclassified")
        spans[key] = (offsets[start], offsets[index])
    _require(index < len(lines))
    _require(isinstance(fields.get("type"), str) and bool(fields["type"].strip()))
    if "generated" in fields:
        generated = fields["generated"]
        _require(isinstance(generated, dict) and set(generated) == {"by", "at"}
                 and all(isinstance(item, str) for item in generated.values()))
    for key in ("title", "description", "status", "stale_after"):
        _require(key not in fields or isinstance(fields[key], str))
    if "tags" in fields:
        _require(isinstance(fields["tags"], list) and all(isinstance(item, str) for item in fields["tags"]))
    body_offset = offsets[index + 1]
    return Note(fields, raw[body_offset:].decode("utf-8"), raw, spans,
                body_offset, offsets[index], newline)


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
            return datetime.fromisoformat(value)
    except ValueError:
        pass
    return None


def freshness(note: Note, now: str) -> str:
    status = note.fields.get("status", "stable")
    if status in ("draft", "deprecated"):
        return status
    if status != "stable":
        return "unknown"
    if "stale_after" in note.fields:
        expiry = _date(note.fields["stale_after"])
        current = _date(now)
        if expiry is None or current is None or expiry <= current:
            return "revalidate"
    return "current"


def _entry(key, value, newline):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    for character in ("\u0085", "\u2028", "\u2029"):
        encoded = encoded.replace(character, "\\u" + format(ord(character), "04x"))
    return (key + ": " + encoded + newline).encode("utf-8")


def _verification_dates(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _verification_dates(item)
    elif isinstance(value, list):
        for item in value:
            yield from _verification_dates(item)
    elif _date(value) is not None:
        yield _date(value)


def render_note(previous: Note | None, args: Json, now: str) -> bytes:
    current = _date(now)
    _require(current is not None)
    basis_date = current.date().isoformat()
    changes = dict(args.get("fields", {}))
    if "stale_after" in changes:
        _require(_date(changes["stale_after"]) is not None)
    retiring = args["action"] == "retire"
    if retiring:
        changes["status"] = "deprecated"
    if previous is None:
        _require(bool(args.get("evidence")))
        changes.setdefault("tags", [])
        changes.setdefault("status", "stable")
        body = args["body"].rstrip() + "\n\nBasis (" + basis_date + "): " + args["evidence"] + "\n"
        changes["generated"] = {"by": "agent:crossreview", "at": now}
        raw = b"---\n" + b"".join(_entry(key, changes[key], "\n") for key in sorted(changes)) + b"---\n" + body.encode()
        parse_note(raw)
        return raw
    newline = previous.newline
    body = previous.body
    if "edit" in args:
        old = args["edit"]["old"].replace("\r\n", "\n").replace("\n", newline)
        new = args["edit"]["new"].replace("\r\n", "\n").replace("\n", newline)
        start = body.find(old)
        _require(start >= 0 and body.find(old, start + 1) == -1)
        body = body.replace(old, new, 1)
    if previous.fields.get("status") == "deprecated" and not retiring:
        _require(bool(args.get("evidence")))
        changes.setdefault("status", "stable")
        body = body.rstrip() + newline * 2 + "Basis (" + basis_date + "): " + args["evidence"] + newline
    changes = {key: value for key, value in changes.items() if previous.fields.get(key) != value}
    if not changes and body == previous.body:
        return previous.raw
    for date in _verification_dates(previous.fields.get("verified")):
        _require(date < current)
    changes["generated"] = {"by": "agent:crossreview", "at": now}
    replacements = []
    additions = []
    for key, value in sorted(changes.items()):
        entry = _entry(key, value, newline)
        if key in previous.spans:
            start, end = previous.spans[key]
            replacements.append((start, end, entry))
        else:
            additions.append(entry)
    raw = previous.raw[:previous.closing_offset] + b"".join(additions) + previous.raw[previous.closing_offset:previous.body_offset] + body.encode()
    for start, end, entry in sorted(replacements, reverse=True):
        raw = raw[:start] + entry + raw[end:]
    parse_note(raw)
    return raw
