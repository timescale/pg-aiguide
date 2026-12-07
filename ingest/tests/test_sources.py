from pathlib import Path

from ingest.markdown_repo.mdx import MdxOptions, convert
from ingest.markdown_repo.sources import (
    SOURCES,
    TIGER,
    blume_variables,
    tiger_variables,
)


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


def test_tiger_pages_use_the_constants_and_components_of_the_site(tmp_path: Path):
    constants = tmp_path / "src" / "constants.ts"
    constants.parent.mkdir()
    constants.write_text(
        "export const PG = 'PostgreSQL';\nexport const CLOUD = `Tiger Cloud`;\n"
    )
    page = tmp_path / "src" / "content" / "docs" / "a.mdx"
    text = """import * as C from "@constants";

<SinceRelease version="2.20.0" product="tsdb" />
<SinceRelease mode="deprecated" />

<Prerequisites context="procedure">
- A {C.CLOUD} service.
</Prerequisites>

<NumberedList>
<NumberedItem title={`Connect to ${C.PG}`}>
Use `{C.PG}` as written.
</NumberedItem>
</NumberedList>

<RelatedContentCard title="Hypertables" description="How they work" href="/learn/hypertables" />

<TestPlan>
1. run SQL: SELECT 1
</TestPlan>
"""
    options = MdxOptions(
        variables=tiger_variables(tmp_path),
        components=TIGER.components,
        link_base="https://www.tigerdata.com/docs",
    )
    assert convert(text, page, tmp_path, options).markdown == (
        "Since TimescaleDB 2.20.0.\nDeprecated.\n\n"
        "**Prerequisites**\n\n- A Tiger Cloud service.\n\n"
        "**Step 1: Connect to PostgreSQL**\n\nUse `{C.PG}` as written.\n\n"
        "- [Hypertables](https://www.tigerdata.com/docs/learn/hypertables): How they work"
    )


def test_each_source_has_its_own_tables():
    tables = [s.pages_table for s in SOURCES.values()]
    tables += [s.chunks_table for s in SOURCES.values()]
    assert len(tables) == len(set(tables))
