"""The skill is rendered from the prompt module, never a second copy of the discipline."""

from agent_memory.cli.main import main
from agent_memory.core import prompts


def test_the_skill_carries_the_same_discipline_the_executor_is_given():
    assert prompts.WRITE_DISCIPLINE in prompts.skill()


def test_the_skill_command_prints_the_rendering(tmp_path, capsys):
    root = tmp_path / "store"
    assert main(["--store", str(root), "init"]) == 0
    capsys.readouterr()
    assert main(["--store", str(root), "skill"]) == 0
    assert capsys.readouterr().out.strip() == prompts.skill().strip()
