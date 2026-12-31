"""저장소를 마켓플레이스로 추가했을 때 설치되는 것들."""

import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
MARKETPLACE = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))


def test_marketplace_points_to_the_plugin():
    [entry] = MARKETPLACE["plugins"]
    folder = ROOT / entry["source"]
    plugin = json.loads((folder / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert plugin["name"] == entry["name"]
    assert (folder / "skills/artex/SKILL.md").is_file()
    # 버전을 적어 두면 번호를 올리기 전까지 Claude Code가 스킬 변경을 받지 않는다.
    assert "version" not in plugin
    assert "version" not in entry


def test_readme_uses_the_real_names():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    [entry] = MARKETPLACE["plugins"]
    selector = f"{entry['name']}@{MARKETPLACE['name']}"
    assert f"claude plugin install {selector}\n" in readme
    assert f"codex plugin add {selector}\n" in readme


def test_skill_and_readme_install_the_same_way():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    skill = (ROOT / "plugin/skills/artex/SKILL.md").read_text(encoding="utf-8")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert "artex" in project["scripts"]
    for command in (
        "curl -LsSf https://astral.sh/uv/install.sh | sh\n",
        'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"',
        "uv tool install git+https://github.com/damho1104/artex-cli\n",
        f"uv tool upgrade {project['name']}",
    ):
        assert command in readme
        assert command in skill
