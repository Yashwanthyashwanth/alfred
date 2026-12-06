"""Standing instructions: always in the prompt, conflicts flagged, a budget that warns before it crowds."""

from alfred.live.gemini import INSTRUCTION_RE, NOTED_RE
from alfred.memory import MemoryStore
from alfred.memory.facts import Facts


def _facts(tmp_path):
    return Facts(MemoryStore(tmp_path / "m.db", tmp_path))


def test_instructions_are_always_in_the_prompt(tmp_path):
    f = _facts(tmp_path)
    f.add_instruction("Only answer questions from Yashwanth.")
    for i in range(30):                                   # plenty of newer facts
        f.add(f"fact number {i}")
    block = f.prompt_block("Yashwanth")
    assert "STANDING INSTRUCTIONS" in block and "Only answer questions from Yashwanth." in block
    assert "fact number 29" in block and "fact number 0" not in block   # facts: recent 20 only


def test_related_instruction_is_flagged_for_a_check(tmp_path):
    f = _facts(tmp_path)
    f.add_instruction("Always answer questions in Kannada.")
    out = f.add_instruction("Always answer questions in English.")
    assert "Saved instruction" in out and "Kannada" in out and "ask Yashwanth which to keep" in out


def test_budget_warns_then_refuses(tmp_path):
    f = _facts(tmp_path)
    f.budget_tokens = 100                                 # 100 tokens ~ 400 characters
    out = ""
    for i in range(6):
        out = f.add_instruction(f"Instruction {i}: " + "be careful about this particular thing " * 1)
    assert "full and should be reviewed" in out or "% full" in out
    assert "reviewed" in f.prompt_block()
    refused = f.add_instruction("One more rule " * 20)
    assert refused.startswith("Not saved") and len(f.instructions()) == 6


def test_false_save_claims_and_instructions_are_caught():
    for s in ["I successfully saved that fact to my memory, sir.", "I shall always remember you.",
              "I will keep your appearance in mind for future reference.", "I'll never forget it."]:
        assert NOTED_RE.search(s), s
    for s in ["I don't remember that.", "Showing the photo now."]:
        assert not NOTED_RE.search(s), s
    for s in ["You should not answer to anyone else other than me.", "From now on speak slowly.",
              "Remember me, this is me."]:
        assert INSTRUCTION_RE.search(s), s
    assert not INSTRUCTION_RE.search("What is my name?")
