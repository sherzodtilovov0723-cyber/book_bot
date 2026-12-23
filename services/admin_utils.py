from __future__ import annotations


def is_admin_user(user_id: int, admin_ids: list[int]) -> bool:
    return user_id in admin_ids


def build_material_caption(
    title: str,
    category: str,
    author: str | None = None,
    description: str | None = None,
) -> str:
    lines = [
        f"<b>📚 {title}</b>",
        f"<b>Fan:</b> {category}",
    ]
    if author:
        lines.append(f"<b>Muallif:</b> {author}")
    if description:
        lines.append("")
        lines.append(description)
    return "\n".join(lines)


def build_channel_post_caption(
    title: str,
    category: str,
    author: str | None = None,
    description: str | None = None,
) -> str:
    lines = [
        f"<b>📚 {title}</b>",
        "",
        f"<b>Fan:</b> {category}",
    ]
    if author:
        lines.append(f"<b>Muallif:</b> {author}")
    if description:
        lines.append("")
        lines.append(description)
    lines.extend([
        "",
        "📲 Botda ko'rish",
    ])
    return "\n".join(lines)
