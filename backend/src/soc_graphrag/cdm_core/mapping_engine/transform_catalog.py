"""Static MP.01 transform contracts used by preflight."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Literal, Mapping

from pydantic import Field, TypeAdapter, ValidationError

from .conditions import same_scalar
from .models import Contract, JsonScalar, NonBlank, TransformCall

type ScalarValue = str | bool | int | float
type BooleanToken = str | bool | int
type Int64 = Annotated[int, Field(ge=-(2**63), le=2**63 - 1)]
type NonEmptyScalars = Annotated[list[JsonScalar], Field(min_length=1)]
type EnumTable = Annotated[dict[str, ScalarValue], Field(min_length=1)]
type AcceptedTextTypes = Annotated[
    list[Literal["string", "integer"]], Field(min_length=1)
]
type Kinds = frozenset[str] | None

SCALAR_KINDS = frozenset({"string", "integer", "number", "boolean"})
_JSON_KINDS = SCALAR_KINDS | {"object", "array", "null"}


class SentinelScope(Contract):
    producer_type: NonBlank
    field: NonBlank
    source_version: NonBlank | None = None


@dataclass(frozen=True, slots=True)
class TransformMetadata:
    version: str
    input_types: tuple[frozenset[str], ...]
    output_type: str
    variadic: bool
    parameters: Mapping[str, TypeAdapter]
    required_parameters: frozenset[str]

    @property
    def input_arity(self) -> tuple[int, int | None]:
        return len(self.input_types), None if self.variadic else len(self.input_types)


def _metadata(output, *inputs, variadic=False, required=(), **parameters):
    return TransformMetadata(
        version="0.1.0",
        input_types=tuple(frozenset(kinds.split()) for kinds in inputs),
        output_type=output,
        variadic=variadic,
        parameters=MappingProxyType(
            {name: TypeAdapter(annotation) for name, annotation in parameters.items()}
        ),
        required_parameters=frozenset(required),
    )


_JSON_INPUT = " ".join(sorted(_JSON_KINDS))
TRANSFORM_CATALOG = MappingProxyType(
    {
        "identity": _metadata("same", _JSON_INPUT),
        "to_integer": _metadata(
            "integer", "integer string", accept=AcceptedTextTypes, min=Int64, max=Int64
        ),
        "to_string": _metadata(
            "string", "string", accept=AcceptedTextTypes, non_empty=bool
        ),
        "to_boolean": _metadata(
            "boolean",
            "boolean",
            true_values=list[BooleanToken],
            false_values=list[BooleanToken],
        ),
        "normalize_ip": _metadata("string", "string"),
        "validate_port": _metadata("integer", "integer", allow_zero=bool),
        "normalize_mac": _metadata("string", "string"),
        "iso_to_epoch_ms": _metadata("integer", "string"),
        "unix_seconds_to_ms": _metadata(
            "integer", "integer", min_ms=Int64, max_ms=Int64
        ),
        "unix_decimal_seconds_to_ms": _metadata("integer", "string", min_ms=Int64, max_ms=Int64),
        "http_target_path": _metadata("string", "string"),
        "http_target_query": _metadata("string", "string"),
        "unix_ms_validate": _metadata("integer", "integer", min_ms=Int64, max_ms=Int64),
        "syslog_to_epoch_ms": _metadata("integer", "string", "object"),
        "apache_to_epoch_ms": _metadata("integer", "string"),
        "enum_lookup": _metadata(
            "table",
            "string integer",
            required=("table",),
            table=EnumTable,
            case=Literal["exact", "ascii_insensitive"],
        ),
        "sentinel_to_missing": _metadata(
            "same",
            "string integer number boolean null",
            required=("values", "source_scope"),
            values=NonEmptyScalars,
            source_scope=SentinelScope,
        ),
        "sum_integers": _metadata(
            "integer",
            "integer",
            "integer",
            variadic=True,
            min_item=Int64,
            max_item=Int64,
        ),
        "coalesce": _metadata(
            "combined",
            _JSON_INPUT,
            _JSON_INPUT,
            variadic=True,
            mode=Literal["first_available", "require_equal"],
            skip_null=bool,
        ),
    }
)

_KIND_BY_TYPE = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    dict: "object",
    list: "array",
    type(None): "null",
}


def value_kind(value) -> str:
    return _KIND_BY_TYPE[type(value)]


class TransformSpecError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class TransformOutput:
    kinds: Kinds
    values: tuple[ScalarValue, ...] | None = None


def _validate_params(call: TransformCall, spec: TransformMetadata) -> None:
    unknown = call.params.keys() - spec.parameters.keys()
    missing = spec.required_parameters - call.params.keys()
    if unknown or missing:
        raise TransformSpecError(
            "INVALID_TRANSFORM_PARAMETERS",
            f"{call.name} has unsupported parameters {sorted(unknown)} or missing parameters {sorted(missing)}",
        )
    for parameter, value in call.params.items():
        try:
            spec.parameters[parameter].validate_python(value, strict=True)
        except ValidationError as error:
            raise TransformSpecError(
                "INVALID_TRANSFORM_PARAMETERS",
                f"Invalid parameter {parameter!r} for {call.name}",
            ) from error

    params = call.params
    for low, high in (("min", "max"), ("min_ms", "max_ms"), ("min_item", "max_item")):
        if low in params and high in params and params[low] > params[high]:
            raise TransformSpecError(
                "INVALID_TRANSFORM_PARAMETERS", f"{low} must not exceed {high}"
            )
    if params.get("case") == "ascii_insensitive":
        keys = params["table"].keys()
        if any(not key.isascii() for key in keys) or len(
            {key.lower() for key in keys}
        ) != len(keys):
            raise TransformSpecError(
                "INVALID_TRANSFORM_PARAMETERS", "Invalid or colliding ASCII enum keys"
            )
    if call.name == "to_boolean" and any(
        same_scalar(left, right)
        for left in params.get("true_values", [])
        for right in params.get("false_values", [])
    ):
        raise TransformSpecError(
            "INVALID_TRANSFORM_PARAMETERS", "Boolean token lists overlap"
        )


def _boolean_token_groups(params):
    if "true_values" not in params and "false_values" not in params:
        return None
    return params.get("true_values", ()), params.get("false_values", ())


def _allowed_input_types(
    call: TransformCall, default: frozenset[str]
) -> frozenset[str]:
    if "accept" in call.params:
        return frozenset(call.params["accept"])
    if call.name == "to_boolean":
        groups = _boolean_token_groups(call.params)
        if groups is not None:
            return frozenset(value_kind(token) for group in groups for token in group)
    return default


def _check_known_input_values(
    call: TransformCall, values: tuple[ScalarValue, ...]
) -> None:
    if call.name == "to_string" and call.params.get("non_empty"):
        if any(
            type(value) is str and (not value or value.isspace()) for value in values
        ):
            raise TransformSpecError(
                "INVALID_TRANSFORM_VALUE", "to_string non_empty rejects blank text"
            )
    if call.name == "to_boolean":
        groups = _boolean_token_groups(call.params)
        if groups is not None and any(
            not any(same_scalar(value, token) for group in groups for token in group)
            for value in values
        ):
            raise TransformSpecError(
                "INVALID_TRANSFORM_VALUE",
                "to_boolean input is outside the declared token tables",
            )


def check_transform_chain(
    calls: list[TransformCall], input_types: tuple[Kinds, ...]
) -> TransformOutput:
    """Check only declared shapes and the possible literal values of a final lookup."""
    if not calls and len(input_types) != 1:
        raise TransformSpecError(
            "INVALID_TRANSFORM_ARITY", "Implicit identity requires one input"
        )

    output = TransformOutput(input_types[0] if input_types else None)
    known_values = None
    for call in calls:
        spec = TRANSFORM_CATALOG.get(call.name)
        if spec is None:
            raise TransformSpecError(
                "UNKNOWN_TRANSFORM", f"Unknown transform {call.name!r}"
            )
        low, high = spec.input_arity
        if len(input_types) < low or (high is not None and len(input_types) > high):
            raise TransformSpecError(
                "INVALID_TRANSFORM_ARITY",
                f"{call.name} cannot take {len(input_types)} inputs",
            )
        _validate_params(call, spec)
        for index, kinds in enumerate(input_types):
            default = spec.input_types[min(index, len(spec.input_types) - 1)]
            allowed = _allowed_input_types(call, default)
            if kinds is not None and not kinds.issubset(allowed):
                raise TransformSpecError(
                    "INVALID_TRANSFORM_TYPES",
                    f"Incompatible input {index + 1} for {call.name}",
                )

        if known_values is not None:
            _check_known_input_values(call, known_values)
        if spec.output_type == "table":
            values = tuple(call.params["table"].values())
            known_values = values
            output = TransformOutput(
                frozenset(value_kind(value) for value in values), values
            )
        elif spec.output_type == "combined":
            output = TransformOutput(
                None if None in input_types else frozenset().union(*input_types)
            )
            known_values = None
        elif spec.output_type != "same":
            output = TransformOutput(frozenset({spec.output_type}))
            known_values = None
        elif call.name == "sentinel_to_missing" and known_values is not None:
            known_values = tuple(
                value
                for value in known_values
                if not any(
                    same_scalar(value, sentinel) for sentinel in call.params["values"]
                )
            )
        input_types = (output.kinds,)
    return output
