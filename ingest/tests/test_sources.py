from pathlib import Path

from ingest.markdown_repo.sources import SOURCES, blume_variables


def test_blume_variables_are_read_from_the_config(tmp_path: Path):
    config = tmp_path / "docs" / "live" / "blume.config.ts"
    config.parent.mkdir(parents=True)
    config.write_text(
        """const config = defineConfig({
  title: "Docs",
  // Values that many pages use. A page writes {{install-base}}.
  variables: {
    "install-base": "https://example.com/install",
    'other': 'x',
  },
  footer: { copyright: "c" },
});
"""
    )
    assert blume_variables(tmp_path) == {
        "{{install-base}}": "https://example.com/install",
        "{{other}}": "x",
    }


def test_a_config_without_variables_has_none(tmp_path: Path):
    config = tmp_path / "docs" / "live" / "blume.config.ts"
    config.parent.mkdir(parents=True)
    config.write_text("export default defineConfig({ title: 'Docs' });\n")
    assert blume_variables(tmp_path) == {}


def test_each_source_has_its_own_tables():
    tables = [s.pages_table for s in SOURCES.values()]
    tables += [s.chunks_table for s in SOURCES.values()]
    assert len(tables) == len(set(tables))
