from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_claude_and_codex_skills_match():
    claude = ROOT / ".claude/skills/refresh-czepeku-catalog/SKILL.md"
    codex = ROOT / ".agents/skills/refresh-czepeku-catalog/SKILL.md"
    assert claude.read_text(encoding="utf-8") == codex.read_text(encoding="utf-8"), (
        "Skill copies differ: edit both .claude/skills and .agents/skills"
    )
