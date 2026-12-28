"""Blender-safe names shared by sources and visualization channels."""

FORBIDDEN_CHANNEL_NAME_CHARACTERS = frozenset(
    '/*&|"^~!,{}()+$#@[];:?<>.-%\\='
)


def unique_channel_name(name: str, used) -> str:
    """Take the first free suffix. Blender bundle keys require underscores."""
    if name not in used:
        return name
    base, _, suffix = name.rpartition("_")
    if not (base and len(suffix) >= 3 and suffix.isascii() and suffix.isdigit()):
        base = name
    index = 1
    while (candidate := f"{base}_{index:03d}") in used:
        index += 1
    return candidate


def sanitize_channel_name(name: str) -> str:
    return "".join(
        "_" if character in FORBIDDEN_CHANNEL_NAME_CHARACTERS else character
        for character in name
    )


def channel_name_error(name: str) -> str | None:
    invalid = sorted(set(name) & FORBIDDEN_CHANNEL_NAME_CHARACTERS)
    if not invalid:
        return None
    characters = " ".join(repr(character) for character in invalid)
    return f"Channel names cannot contain: {characters}"


def validate_channel_name(name: str) -> str:
    error = channel_name_error(name)
    if error is not None:
        raise ValueError(error)
    return name
