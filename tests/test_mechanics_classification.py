import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import services.classification.pipeline as pipeline
from database.models import Base, Channel, RawContent
from services.classification.classifier import (
    classify_mechanics_subject,
    classify_raw_content,
)
from services.classification.detector import detect_language_and_script


def test_language_detector_identifies_supported_scripts_and_unknown():
    assert detect_language_and_script("gidravlika.pdf", "Suyuqlik mexanikasi") == "uz_latn"
    assert detect_language_and_script("teoriya.djvu", "Теория упругости") == "ru"
    assert detect_language_and_script("qollanma.pdf", "Ўқув қўлланма") == "uz_latn"
    assert detect_language_and_script("fluid_mechanics.pdf", "Introduction to fluid mechanics") == "en"
    assert detect_language_and_script("scan.pdf", "1234") == "unknown"


def test_mechanics_classifier_returns_matching_category_or_uncategorized():
    assert classify_mechanics_subject(
        "sopromat.pdf",
        "Сопротивление материалов",
    ) == "Strength of Materials"
    assert classify_mechanics_subject(
        "fluid_mechanics.pdf",
        "Introduction to fluid mechanics",
    ) == "Fluid & Gas Mechanics"
    assert classify_mechanics_subject(
        "fluent_tutorial.pdf",
        "ANSYS Fluent computational fluid dynamics",
    ) == "Fluid & Gas Mechanics"
    assert classify_mechanics_subject(
        "teoriya_uprugosti.djvu",
        "Elastiklik nazariyasi",
    ) == "Solid Mechanics & Elasticity"
    assert classify_mechanics_subject(
        "Analytical_Dynamics.pdf",
        "Lagrange and Hamilton methods",
    ) == "Theoretical Mechanics"
    assert classify_mechanics_subject(
        "hydrodynamics.pdf",
        "Fluid dynamics",
    ) == "Fluid & Gas Mechanics"
    assert classify_mechanics_subject("unknown.pdf", "Random document") == "Uncategorized"
    assert classify_mechanics_subject(
        "mechanics.pdf",
        "Fluid mechanics and strength of materials",
    ) == "Uncategorized"


def test_classify_raw_content_sets_detector_fields():
    resource = RawContent(
        title="Suyuqlik mexanikasi",
        description="Gidravlika bo'yicha darslik",
        text="",
        media_metadata={"file_name": "gidravlika.pdf"},
    )

    classify_raw_content(resource)

    assert resource.language_code == "uz_latn"
    assert resource.subject_category == "Fluid & Gas Mechanics"
    assert resource.is_classified is True


def test_pipeline_classifies_persisted_pending_resources(monkeypatch):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(
            engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(pipeline, "async_session", factory)

        async with factory() as session:
            channel = Channel(telegram_chat_id=-100123, title="Test")
            session.add(channel)
            await session.flush()
            session.add(
                RawContent(
                    channel_id=channel.id,
                    message_id=10,
                    title="Теоретическая механика",
                    text="Статика и кинематика",
                )
            )
            await session.commit()

        assert await pipeline.classify_pending_resources(batch_size=1) == 1
        assert await pipeline.classify_pending_resources(batch_size=1) == 0

        async with factory() as session:
            resource = (
                await session.execute(select(RawContent))
            ).scalar_one()
            assert resource.language_code == "ru"
            assert resource.subject_category == "Theoretical Mechanics"
            assert resource.is_classified is True

        await engine.dispose()

    asyncio.run(run())
