from services.admin_utils import (
    build_material_caption,
    build_channel_post_caption,
    is_admin_user,
)


def test_is_admin_user():
    assert is_admin_user(101, [101, 202, 303]) is True
    assert is_admin_user(404, [101, 202, 303]) is False


def test_build_material_caption():
    text = build_material_caption(
        title="Algebra",
        category="Matematika",
        author="A. Ahmadov",
        description="Yangi material",
    )

    assert "Algebra" in text
    assert "Matematika" in text
    assert "A. Ahmadov" in text
    assert "Yangi material" in text


def test_build_channel_post_caption():
    text = build_channel_post_caption(
        title="Algebra",
        category="Matematika",
        author="A. Ahmadov",
        description="Yangi material",
    )

    assert "<b>📚 Algebra</b>" in text
    assert "Matematika" in text
    assert "A. Ahmadov" in text
    assert "Botda ko'rish" in text
