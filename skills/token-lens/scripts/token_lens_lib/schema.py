"""Minimal JSON Schema (2020-12 subset) validator for TokenLens reports.

Supports: type, const, enum, properties, required, additionalProperties,
items, minItems, minimum, minLength, maxLength, pattern, anyOf, oneOf and
local $ref (#/$defs/...). Enough to validate the shipped report schema.
"""

import json
import os
import re

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def default_schema_path():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "..", "..", "assets", "schemas", "report.schema.json"))


def load_schema(path=None):
    with open(path or default_schema_path(), "r", encoding="utf-8") as fh:
        return json.load(fh)


def validate(instance, schema, root=None, path="$", errors=None, limit=50):
    if errors is None:
        errors = []
    root = root or schema
    if len(errors) >= limit:
        return errors
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            errors.append("%s: unsupported $ref %s" % (path, ref))
            return errors
        target = root
        for part in ref[2:].split("/"):
            target = target[part]
        return validate(instance, target, root, path, errors, limit)
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_TYPES[x](instance) for x in types):
            errors.append("%s: expected %s" % (path, "/".join(types)))
            return errors
    if "const" in schema and instance != schema["const"]:
        errors.append("%s: expected constant %r" % (path, schema["const"]))
    if "enum" in schema and instance not in schema["enum"]:
        errors.append("%s: %r not in %r" % (path, instance, schema["enum"]))
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append("%s: %r does not match %s" % (path, instance[:60], schema["pattern"]))
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append("%s: longer than %d" % (path, schema["maxLength"]))
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append("%s: shorter than %d" % (path, schema["minLength"]))
    if _TYPES["number"](instance) and "minimum" in schema and instance < schema["minimum"]:
        errors.append("%s: below minimum %s" % (path, schema["minimum"]))
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append("%s: missing required %r" % (path, key))
        props = schema.get("properties", {})
        for key, val in instance.items():
            if key in props:
                validate(val, props[key], root, "%s.%s" % (path, key), errors, limit)
            elif schema.get("additionalProperties") is False:
                errors.append("%s: unexpected property %r" % (path, key))
            elif isinstance(schema.get("additionalProperties"), dict):
                validate(val, schema["additionalProperties"], root, "%s.%s" % (path, key), errors, limit)
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(instance):
                validate(item, schema["items"], root, "%s[%d]" % (path, i), errors, limit)
    if "anyOf" in schema:
        if not any(not validate(instance, s, root, path, [], limit) for s in schema["anyOf"]):
            errors.append("%s: does not match any allowed shape" % path)
    if "oneOf" in schema:
        n = sum(1 for s in schema["oneOf"] if not validate(instance, s, root, path, [], limit))
        if n != 1:
            errors.append("%s: matches %d shapes, expected exactly 1" % (path, n))
    return errors


def validate_report(report, schema=None):
    return validate(report, schema or load_schema())
