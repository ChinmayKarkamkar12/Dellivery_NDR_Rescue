from app.db.enums import Language
from app.voice import speech


def test_hours_are_said_as_a_range_and_text_is_escaped() -> None:
    twiml = speech.ask(
        ["Between 5\u20139 pm <today>?"], ["Tomorrow 9\u20131"], Language.EN, "https://x/k"
    )

    assert "Between 5 to 9 pm &lt;today&gt;?" in twiml
    assert "For Tomorrow 9 to 1, press 1." in twiml
    assert '<Pause length="1"/>' in twiml


def test_every_language_has_a_voice_and_its_lines() -> None:
    for language in Language:
        assert language in speech.VOICES
        assert speech.BYE[language] and speech.WORKING[language]
        assert speech.options(["a"], language)
