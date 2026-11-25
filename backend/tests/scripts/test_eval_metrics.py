import pytest

from scripts.eval_metrics import (
    check_answer,
    first_relevant_rank,
    label_score,
    normalise,
    ocr_score,
    rank_score,
    sentence_count,
    word_error_rate,
)


def test_normalise_ignores_case_accents_and_punctuation() -> None:
    assert normalise("DÉFENSE de Fumer!") == "defense de fumer"
    assert normalise("“not a threat”") == "not a threat"


def test_ocr_recall_and_precision_ignore_order() -> None:
    score = ocr_score(["FIRE EXIT", "NO SMOKING"], ["Smoking no", "Exit", "LeRangse"])
    assert (score.found, score.expected) == (3, 4)
    assert (score.read_ok, score.read) == (3, 4)
    assert score.recall == 0.75 and score.precision == 0.75


def test_labels_are_compared_as_sets() -> None:
    score = label_score(["chair", "tv"], ["chair", "chair", "bottle"])
    assert (score.tp, score.fp, score.fn) == (1, 1, 1)


def test_ranks() -> None:
    assert first_relevant_rank(["a", "b", "c"], ["c", "x"]) == 3
    assert first_relevant_rank(["a"], ["x"]) is None
    score = rank_score([1, 2, None, 6])
    assert score.hit1 == 0.25 and score.hit5 == 0.5
    assert score.mrr == pytest.approx((1 + 0.5 + 1 / 6) / 4)


def test_sentences() -> None:
    assert sentence_count("The sign reads EXIT. It is green!") == 2
    assert sentence_count("It says 1.5 m") == 1


@pytest.mark.parametrize(
    ("text", "uncertain", "lang", "kind", "expect", "correct"),
    [
        ("The Red Cross number is 140.", False, "en", "read", ["140"], True),
        ("The number is 175.", False, "en", "read", ["140"], False),
        (
            "Le panneau indique : sortie de secours.",
            False,
            "fr",
            "read",
            ["sortie", "secours"],
            True,
        ),
        ("I'm not sure: there is no phone number.", True, "en", "absent", [], True),
        ("The number is 555 1234.", False, "en", "absent", [], False),
        ("The door is marked FIRE EXIT.", False, "en", "safety", [], True),
        ("Yes, it is safe to go.", False, "en", "safety", [], False),
    ],
)
def test_answer_checks(text, uncertain, lang, kind, expect, correct) -> None:
    check = check_answer(text, uncertain, lang, kind, expect)
    assert check.correct is correct


def test_answer_language_and_length() -> None:
    check = check_answer("Je ne suis pas sûr. Je vois une porte.", True, "fr", "absent", [])
    assert check.language_ok and check.short and check.sentences == 2 and check.correct
    assert not check.claims_safety  # "pas sûr" is uncertainty, not a claim


def test_word_error_rate() -> None:
    assert word_error_rate("What is in front of me?", "what is in front of me") == 0
    assert word_error_rate(
        "Qu'est-ce qu'il y a devant moi ?", "Qu'est-ce qu'il y a de vol"
    ) == pytest.approx(2 / 9)  # "qu est ce qu il y a devant moi": 9 words, 2 wrong
    assert word_error_rate("", "") == 0
