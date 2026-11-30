"""Task 4: prompt changes, within the token budgets the tests assert."""
from app.llm.prompts import ANSWER_SYSTEM
from app.rag.tokens import count_tokens


def test_the_challenge_hint_rule_is_gone():
    assert "Challenge" not in ANSWER_SYSTEM and "hint first" not in ANSWER_SYSTEM


def test_a_bare_sensor_name_gets_two_sentences_and_a_question():
    low = ANSWER_SYSTEM.lower()
    assert "bare sensor name" in low and "2 sentences" in low and "ask" in low


def test_the_answer_prompt_stays_within_its_budget():
    assert count_tokens(ANSWER_SYSTEM) <= 200
