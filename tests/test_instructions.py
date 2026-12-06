"""Standing instructions: always in the prompt, conflicts flagged, a budget that warns before it crowds."""

import asyncio

from alfred.live.gemini import NOTED_RE, GeminiLive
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
    assert "fact number" not in block                     # facts are retrieved by relevance, not listed


def test_relevant_facts_are_shared_once_per_session(tmp_path):
    f = _facts(tmp_path)
    f.add("Yashwanth's mother was holding a mosquito racket, not a badminton racket.", "correction")
    f.add("Yashwanth is a software engineer.")
    f.add_instruction("Only answer questions from Yashwanth.")
    g = GeminiLive.__new__(GeminiLive)
    g.facts, g._facts_shared, notes = f, set(), []

    async def note(text):
        notes.append(text)
    g.note = note
    asyncio.run(g._share_facts("what was my mother holding, the racket?"))
    assert len(notes) == 1 and "mosquito racket" in notes[0] and "software" not in notes[0]
    asyncio.run(g._share_facts("tell me about that racket again"))
    assert len(notes) == 1                                # already given this session
    asyncio.run(g._share_facts("what is the weather like"))
    assert len(notes) == 1                                # nothing relevant: nothing sent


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


def test_false_save_claims_are_caught():
    for s in ["I successfully saved that fact to my memory, sir.", "I shall always remember you.",
              "I will keep your appearance in mind for future reference.", "I'll never forget it."]:
        assert NOTED_RE.search(s), s
    for s in ["I don't remember that.", "Showing the photo now."]:
        assert not NOTED_RE.search(s), s
