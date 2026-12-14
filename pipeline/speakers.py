from collections.abc import Iterable, Mapping


def parse_display_names(raw: str | None) -> dict[str, str]:
    if raw is None:
        return {}
    names: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        label, sep, name = item.partition("=")
        label, name = label.strip(), name.strip()
        if not sep or not label or not name:
            raise ValueError(f"Invalid speaker mapping: {item!r}（格式應為 SPEAKER_XX=名稱）")
        names[label] = name
    return names


def format_display_names(names: Mapping[str, str]) -> str | None:
    """將 ``{label: display_name}`` 映射格式化為 ``SPEAKER_XX=名稱,...`` 字串；全空時回傳 ``None``。"""
    parts = [
        f"{lbl.strip()}={name.strip()}"
        for lbl, name in sorted(names.items())
        if isinstance(lbl, str) and lbl.strip() and isinstance(name, str) and name.strip()
    ]
    return ",".join(parts) if parts else None


def display_name(label: str, names: dict[str, str]) -> str:
    return names.get(label, label)


def unknown_labels(names: dict[str, str], labels_found: Iterable[str]) -> list[str]:
    return sorted(set(names) - set(labels_found))
