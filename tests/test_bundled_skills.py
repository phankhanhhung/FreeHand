"""Skills that ship with the harness: offered in every folder, trusted or not, and replaced by the person's own or a
trusted project's skill of the same name."""
from pathlib import Path

import freehand
from freehand import session

BUNDLED = Path(freehand.__file__).resolve().parent / "skills"


def test_the_kf_skill_ships_with_a_name_a_description_and_its_launcher():
    meta = session.front_matter((BUNDLED / "kf" / "SKILL.md").read_text(encoding="utf-8"))
    assert meta["name"] == "kf" and "kf" in meta["description"]
    launcher = BUNDLED / "kf" / "scripts" / "kf"
    assert launcher.is_file() and launcher.stat().st_mode & 0o111


def test_bundled_skills_are_offered_everywhere_and_a_personal_one_replaces_them(tmp_path, isolated_home, monkeypatch):
    bundled = tmp_path / "bundled"
    (bundled / "kf").mkdir(parents=True)
    (bundled / "kf" / "SKILL.md").write_text("---\nname: kf\ndescription: bundled K reasoning\n---\nbody\n")
    monkeypatch.setattr(session, "BUNDLED_SKILLS", bundled)
    work = tmp_path / "work"
    work.mkdir()

    for project in (True, False):
        assert "- kf: bundled K reasoning" in session.context_block(work, project=project)

    mine = isolated_home / "skills" / "kf"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("---\nname: kf\ndescription: my own kf\n---\n")
    assert [(s["name"], s["description"]) for s in session.skills(work)] == [("kf", "my own kf")]


def test_knowledge_skill_is_discoverable_and_receives_slash_arguments(tmp_path, monkeypatch):
    from freehand import usercommands

    monkeypatch.setattr(session, 'BUNDLED_SKILLS', BUNDLED)
    skill, = (s for s in session.skills(tmp_path, project=False) if s['name'] == 'knowledge')
    assert skill['model_invocation'] and 'Fastpath' in skill['description']
    assert '- knowledge: ' in session.context_block(tmp_path, project=False)
    prompt = usercommands.expand(tmp_path, '/knowledge Đối chiếu hồ sơ 17', project=False)
    assert str(BUNDLED / 'knowledge' / 'SKILL.md') in prompt
    assert prompt.endswith('Đối chiếu hồ sơ 17')
