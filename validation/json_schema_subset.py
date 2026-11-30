"""Validacion JSON Schema 2020-12 restringida a las palabras clave que usan los contratos de P3.

Existe porque la etapa sintactica de validate_decision.py solo comprobaba los campos de primer
nivel y de cada candidato: no aplicaba formatos, patrones, rangos, longitudes ni las reglas
condicionales de los esquemas. No se usa una biblioteca externa para no anadir dependencias.

El alcance es cerrado a proposito:
- Solo se aplican las palabras clave de ASSERTION_KEYWORDS; las de ANNOTATION_KEYWORDS se ignoran.
- Cualquier otra palabra clave, un $ref no local o un formato desconocido lanzan
  UnsupportedSchemaError. Un esquema futuro nunca queda validado a medias en silencio.
- "format": "date-time" se trata como asercion: RFC 3339 con zona horaria obligatoria.
- const, enum y uniqueItems usan igualdad JSON: false no es igual a 0 ni true a 1.
- "pattern" no esta anclado, como en ECMA-262. Un "$" final solo casa al final de la cadena;
  en Python casaria tambien antes de un salto de linea final.
- Tras un error de "type" no se evaluan las demas palabras clave de ese nodo.
- Los errores de "required" y "additionalProperties" apuntan al miembro ausente o sobrante.
"""

import json
import math
import re
from datetime import datetime


ANNOTATION_KEYWORDS = frozenset({"$schema", "$id", "$defs", "title", "description"})
ASSERTION_KEYWORDS = frozenset({
    "type", "const", "enum",
    "required", "properties", "additionalProperties", "maxProperties",
    "items", "minItems", "uniqueItems",
    "minLength", "maxLength", "pattern", "format",
    "minimum", "maximum",
    "$ref", "allOf", "oneOf", "if", "then",
})
SUPPORTED_FORMATS = frozenset({"date-time"})
JSON_TYPES = frozenset({"null", "boolean", "object", "array", "number", "integer", "string"})

_DATE_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})",
    re.ASCII,
)
_PATTERN_CACHE: dict[str, re.Pattern] = {}


class UnsupportedSchemaError(ValueError):
    """El esquema usa algo que este validador no aplica."""


# ============================================================
# Utilidades
# ============================================================

def pointer_token(token) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def child_path(path: str, token) -> str:
    return f"{path}/{pointer_token(token)}"


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def matches_type(value, type_name: str) -> bool:
    if type_name == "null":
        return value is None
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "number":
        return is_number(value)
    if type_name == "integer":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, float) and math.isfinite(value) and value.is_integer()
    raise UnsupportedSchemaError(f"tipo JSON desconocido: {type_name!r}")


def json_equal(left, right) -> bool:
    """Igualdad JSON: a diferencia de Python, un booleano nunca es igual a un numero."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if is_number(left) and is_number(right):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(left[k], right[k]) for k in left)
    return type(left) is type(right) and left == right


def is_date_time(value: str) -> bool:
    if not _DATE_TIME.fullmatch(value):
        return False
    normalized = value.upper()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return parsed.tzinfo is not None


def compile_pattern(pattern: str) -> re.Pattern:
    compiled = _PATTERN_CACHE.get(pattern)
    if compiled is not None:
        return compiled
    source = pattern
    if source.endswith("$"):
        before = source[:-1]
        backslashes = len(before) - len(before.rstrip("\\"))
        if backslashes % 2 == 0:
            source = before + r"\Z"
    try:
        compiled = re.compile(source)
    except re.error as exc:
        raise UnsupportedSchemaError(f"patron no compilable {pattern!r}: {exc}") from exc
    _PATTERN_CACHE[pattern] = compiled
    return compiled


def display(value) -> str:
    return json.dumps(value, ensure_ascii=False)


# ============================================================
# Comprobacion del propio esquema
# ============================================================

def assert_supported(schema, location: str = "#") -> None:
    """Recorre todo el esquema, incluidas las $defs no referenciadas, y falla ante lo no soportado."""
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise UnsupportedSchemaError(f"{location}: un esquema debe ser un objeto o un booleano")

    unknown = sorted(set(schema) - ANNOTATION_KEYWORDS - ASSERTION_KEYWORDS)
    if unknown:
        raise UnsupportedSchemaError(f"{location}: palabras clave no soportadas: {', '.join(unknown)}")
    if "format" in schema and schema["format"] not in SUPPORTED_FORMATS:
        raise UnsupportedSchemaError(f"{location}: formato no soportado {schema['format']!r}")
    if "$ref" in schema and not (isinstance(schema["$ref"], str) and schema["$ref"].startswith("#/")):
        raise UnsupportedSchemaError(f"{location}: solo se admiten $ref locales ('#/...')")
    if "type" in schema:
        names = [schema["type"]] if isinstance(schema["type"], str) else list(schema["type"])
        unknown_types = [name for name in names if name not in JSON_TYPES]
        if unknown_types:
            raise UnsupportedSchemaError(f"{location}: tipos JSON desconocidos {unknown_types}")
    if "pattern" in schema:
        compile_pattern(schema["pattern"])

    for keyword in ("properties", "$defs"):
        for name, subschema in schema.get(keyword, {}).items():
            assert_supported(subschema, f"{location}/{keyword}/{pointer_token(name)}")
    for keyword in ("items", "additionalProperties", "if", "then"):
        if keyword in schema:
            assert_supported(schema[keyword], f"{location}/{keyword}")
    for keyword in ("allOf", "oneOf"):
        for index, subschema in enumerate(schema.get(keyword, [])):
            assert_supported(subschema, f"{location}/{keyword}/{index}")


# ============================================================
# Validacion de una instancia
# ============================================================

def validate(instance, schema) -> list[dict]:
    """Devuelve la lista de errores; vacia si la instancia cumple el esquema."""
    assert_supported(schema)
    errors: list[dict] = []
    _validate(instance, schema, schema, "", "#", errors)
    return errors


def _error(errors: list, keyword: str, path: str, schema_path: str, message: str, **extra) -> None:
    errors.append({"keyword": keyword, "path": path, "schema_path": schema_path,
                   "message": message, **extra})


def _resolve_ref(root: dict, ref: str):
    current = root
    for raw in ref[2:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or token not in current:
            raise UnsupportedSchemaError(f"$ref no resoluble: {ref}")
        current = current[token]
    return current


def _errors_of(instance, schema, root, path, schema_path) -> list[dict]:
    collected: list[dict] = []
    _validate(instance, schema, root, path, schema_path, collected)
    return collected


def _validate(instance, schema, root, path: str, schema_path: str, errors: list) -> None:
    if schema is True:
        return
    if schema is False:
        _error(errors, "false", path, schema_path, "el esquema no admite ningun valor")
        return

    if "type" in schema:
        names = [schema["type"]] if isinstance(schema["type"], str) else list(schema["type"])
        if not any(matches_type(instance, name) for name in names):
            _error(errors, "type", path, f"{schema_path}/type",
                   f"se esperaba {' o '.join(names)}", expected=names)
            return

    if "$ref" in schema:
        ref = schema["$ref"]
        _validate(instance, _resolve_ref(root, ref), root, path, ref, errors)

    if "const" in schema and not json_equal(instance, schema["const"]):
        _error(errors, "const", path, f"{schema_path}/const", f"debe ser {display(schema['const'])}")
    if "enum" in schema and not any(json_equal(instance, option) for option in schema["enum"]):
        _error(errors, "enum", path, f"{schema_path}/enum",
               f"debe ser uno de {display(schema['enum'])}")

    if isinstance(instance, dict):
        _validate_object(instance, schema, root, path, schema_path, errors)
    elif isinstance(instance, list):
        _validate_array(instance, schema, root, path, schema_path, errors)
    elif isinstance(instance, str):
        _validate_string(instance, schema, path, schema_path, errors)
    elif is_number(instance):
        _validate_number(instance, schema, path, schema_path, errors)

    for index, subschema in enumerate(schema.get("allOf", [])):
        _validate(instance, subschema, root, path, f"{schema_path}/allOf/{index}", errors)

    if "oneOf" in schema:
        valid = [
            index for index, subschema in enumerate(schema["oneOf"])
            if not _errors_of(instance, subschema, root, path, f"{schema_path}/oneOf/{index}")
        ]
        if len(valid) != 1:
            _error(errors, "oneOf", path, f"{schema_path}/oneOf",
                   f"debe cumplir exactamente una alternativa; cumple {len(valid)}")

    if "if" in schema and "then" in schema:
        if not _errors_of(instance, schema["if"], root, path, f"{schema_path}/if"):
            _validate(instance, schema["then"], root, path, f"{schema_path}/then", errors)


def _validate_object(instance: dict, schema: dict, root, path, schema_path, errors) -> None:
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in instance:
            _error(errors, "required", child_path(path, name), f"{schema_path}/required",
                   "campo obligatorio ausente")
    for name, value in instance.items():
        if name in properties:
            _validate(value, properties[name], root, child_path(path, name),
                      f"{schema_path}/properties/{pointer_token(name)}", errors)
        elif "additionalProperties" in schema:
            extra = schema["additionalProperties"]
            if extra is False:
                _error(errors, "additionalProperties", child_path(path, name),
                       f"{schema_path}/additionalProperties", "campo no permitido")
            else:
                _validate(value, extra, root, child_path(path, name),
                          f"{schema_path}/additionalProperties", errors)
    if "maxProperties" in schema and len(instance) > schema["maxProperties"]:
        _error(errors, "maxProperties", path, f"{schema_path}/maxProperties",
               f"admite como mucho {schema['maxProperties']} campo(s)")


def _validate_array(instance: list, schema: dict, root, path, schema_path, errors) -> None:
    if "items" in schema:
        for index, item in enumerate(instance):
            _validate(item, schema["items"], root, child_path(path, index),
                      f"{schema_path}/items", errors)
    if "minItems" in schema and len(instance) < schema["minItems"]:
        _error(errors, "minItems", path, f"{schema_path}/minItems",
               f"exige al menos {schema['minItems']} elemento(s)")
    if schema.get("uniqueItems") is True:
        for i in range(len(instance)):
            if any(json_equal(instance[i], instance[j]) for j in range(i)):
                _error(errors, "uniqueItems", child_path(path, i), f"{schema_path}/uniqueItems",
                       "elemento repetido")
                break


def _validate_string(instance: str, schema: dict, path, schema_path, errors) -> None:
    if "minLength" in schema and len(instance) < schema["minLength"]:
        _error(errors, "minLength", path, f"{schema_path}/minLength",
               f"exige al menos {schema['minLength']} caracter(es)")
    if "maxLength" in schema and len(instance) > schema["maxLength"]:
        _error(errors, "maxLength", path, f"{schema_path}/maxLength",
               f"admite como mucho {schema['maxLength']} caracter(es)")
    if "pattern" in schema and not compile_pattern(schema["pattern"]).search(instance):
        _error(errors, "pattern", path, f"{schema_path}/pattern",
               f"no cumple el patron {schema['pattern']}")
    if schema.get("format") == "date-time" and not is_date_time(instance):
        _error(errors, "format", path, f"{schema_path}/format",
               "no es una fecha RFC 3339 con zona horaria")


def _validate_number(instance, schema: dict, path, schema_path, errors) -> None:
    if "minimum" in schema and instance < schema["minimum"]:
        _error(errors, "minimum", path, f"{schema_path}/minimum", f"debe ser >= {schema['minimum']}")
    if "maximum" in schema and instance > schema["maximum"]:
        _error(errors, "maximum", path, f"{schema_path}/maximum", f"debe ser <= {schema['maximum']}")
