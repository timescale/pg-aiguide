from pathlib import Path, PurePosixPath

import pytest
from ingest.markdown_repo.mdx import (
    ConversionError,
    MdxOptions,
    annotate_headings,
    clean_heading,
    convert,
    github_slug,
    route_of,
    split_frontmatter,
)

ROOT = Path("/repo")
PAGE = ROOT / "page.mdx"


def markdown(text: str, **options) -> str:
    return convert(text, PAGE, ROOT, MdxOptions(**options)).markdown


def test_frontmatter_is_parsed_and_removed():
    frontmatter, body = split_frontmatter("---\ntitle: A\ndraft: true\n---\nBody\n")
    assert frontmatter == {"title": "A", "draft": True}
    assert body == "Body\n"


def test_text_without_frontmatter_is_unchanged():
    assert split_frontmatter("Body\n---\n") == ({}, "Body\n---\n")


def test_imports_exports_and_comments_are_removed():
    text = """import A from "./a.astro";
import {
  B,
  C,
} from "lib";
export const meta = {
  a: 1,
};

{/* hidden */}
<!-- also hidden -->
Text that says import is a word, and export too.
import data into the table with COPY.
"""
    assert markdown(text) == (
        "Text that says import is a word, and export too.\n"
        "import data into the table with COPY."
    )


def test_code_is_left_alone():
    text = """Use `<Tabs>` and `{C.PG}`.

```mdx
import X from "x";
<Callout variant="note">{C.PG}</Callout>
```
"""
    assert markdown(text, variables={"{C.PG}": "PostgreSQL"}) == text.strip()


def test_variables_are_replaced_in_text_and_optionally_in_code():
    text = "Get {{base}}/a.\n\n```\ncurl {{base}}/a\n```"
    variables = {"{{base}}": "https://x"}
    assert markdown(text, variables=variables) == (
        "Get https://x/a.\n\n```\ncurl {{base}}/a\n```"
    )
    assert markdown(text, variables=variables, variables_in_code=True) == (
        "Get https://x/a.\n\n```\ncurl https://x/a\n```"
    )


def test_the_longest_variable_wins():
    variables = {"{C.PG}": "PostgreSQL", "{C.PG_CONNECTOR}": "connector"}
    assert markdown("{C.PG_CONNECTOR} for {C.PG}", variables=variables) == (
        "connector for PostgreSQL"
    )


def test_steps_are_numbered_and_code_is_dedented():
    text = """<Steps>
  <Step title="Download">
    Fetch it:

    ```bash
    curl x |
      sh
    ```
  </Step>
  <Step title="Run">
    Run it.
  </Step>
</Steps>
"""
    assert markdown(text) == (
        "**Step 1: Download**\n\nFetch it:\n\n```bash\ncurl x |\n  sh\n```\n\n"
        "**Step 2: Run**\n\nRun it."
    )


def test_tabs_keep_their_labels():
    text = """<Tabs>
<TabItem label="Debian">
Use `apt`.
</TabItem>
<Tab title="RHEL">
Use `dnf`.
</Tab>
</Tabs>"""
    assert markdown(text) == "**Debian**\n\nUse `apt`.\n\n**RHEL**\n\nUse `dnf`."


def test_callouts_and_directives_become_labels():
    assert markdown('<Callout variant="warning">Careful.</Callout>') == (
        "**Warning:** Careful."
    )
    assert markdown(":::note\nRead this.\n:::") == "**Note:** Read this."
    assert markdown(":::tip[Faster]\nUse COPY.\n:::") == "**Tip: Faster**\n\nUse COPY."


def test_cards_become_links():
    text = '<Card title="Install" href="/install" icon="x">\n  Install it.\n</Card>'
    assert markdown(text, link_base="https://x/docs") == (
        "- [Install](https://x/docs/install): Install it."
    )


def test_unknown_components_keep_their_children():
    text = "<Fancy level={2}>\n  Kept text.\n</Fancy>\n\n<Widget />\nAfter."
    assert markdown(text) == "Kept text.\n\nAfter."


def test_custom_handlers_replace_the_default():
    handlers = {"Since": lambda attrs, _inner: f"Since {attrs['version']}."}
    assert markdown('<Since version="2.1" />', components=handlers) == "Since 2.1."


def test_placeholders_in_prose_are_not_components():
    text = "Connect to <HOST> as <Password> on <YOUR_PORT>."
    assert markdown(text) == text


def test_attribute_values_can_hold_braces_and_angle_brackets():
    text = "<Panel title={'A > B'} data={{ a: [1, 2] }}>\nInside.\n</Panel>"
    assert markdown(text) == "**A > B**\n\nInside."
    assert markdown("<Panel title={2 > 1}>\nInside.\n</Panel>") == (
        "**{2 > 1}**\n\nInside."
    )


def test_variables_in_attributes_are_replaced():
    variables = {"{C.PG}": "PostgreSQL", "${C.PG}": "PostgreSQL"}
    text = """<Steps>
<Step title={`Connect to ${C.PG}`}>
Run `psql`.
</Step>
<Step title={C.PG}>
Done.
</Step>
<Step title={`In ${C.PG}, click \\`Save\\``}>
Use `x`.
</Step>
</Steps>"""
    assert markdown(text, variables=variables) == (
        "**Step 1: Connect to PostgreSQL**\n\nRun `psql`.\n\n"
        "**Step 2: PostgreSQL**\n\nDone.\n\n"
        "**Step 3: In PostgreSQL, click `Save`**\n\nUse `x`."
    )


def test_html_headings_become_markdown_headings():
    text = '<Entry date="2026-01-01">\n  <h2 id="x" slot="heading">New thing</h2>\n\n  Text.\n</Entry>'
    assert markdown(text) == "## New thing (#new-thing)\n\nText."


def test_root_links_get_the_site_base():
    text = "[a](/x#y) [b](https://e.com/z) [c](#here) [d](//cdn/x)"
    assert markdown(text, link_base="https://s/docs") == (
        "[a](https://s/docs/x#y) [b](https://e.com/z) [c](#here) [d](//cdn/x)"
    )


def test_headings_get_anchors_and_repeats_get_a_suffix():
    text = "## Set up `psql`\n\n## Returns\n\n```\n## not a heading\n```\n\n## Returns"
    assert annotate_headings(text).split("\n") == [
        "## Set up `psql` (#set-up-psql)",
        "",
        "## Returns (#returns)",
        "",
        "```",
        "## not a heading",
        "```",
        "",
        "## Returns (#returns-1)",
    ]


def test_heading_helpers():
    assert github_slug("What's new in v2.0?") == "whats-new-in-v20"
    assert clean_heading("[Install](/install) guide (#install-guide)") == (
        "Install guide"
    )


@pytest.mark.parametrize(
    ("path", "route"),
    [
        ("(01-start)/index.mdx", ""),
        ("(01-start)/01-install.mdx", "install"),
        ("04-services/(a)/02-connect.md", "services/connect"),
        ("changelog/2026.12.0-beta.mdx", "changelog/2026.12.0-beta"),
    ],
)
def test_routes(path: str, route: str):
    assert (
        route_of(PurePosixPath(path), strip_order_prefix=True, drop_route_groups=True)
        == route
    )


def test_routes_keep_prefixes_and_groups_by_default():
    assert route_of(PurePosixPath("(a)/01-b/index.mdx")) == "(a)/01-b"


def test_imports_of_other_components_are_ignored(tmp_path: Path):
    (tmp_path / "Widget.astro").write_text("<div>Not markdown.</div>")
    page = tmp_path / "page.mdx"
    text = 'import Widget from "./Widget.astro";\n\nBefore.\n\n<Widget />\n\nAfter.'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == ("Before.\n\nAfter.")


def test_a_partial_is_inlined_at_the_indent_of_its_tag(tmp_path: Path):
    (tmp_path / "_part.mdx").write_text("---\ntitle: P\n---\n\nLine one.\nLine two.\n")
    page = tmp_path / "page.mdx"
    text = 'import Part from "./_part.mdx";\n\n- Item\n\n  <Part />\n'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "- Item\n\n  Line one.\n  Line two."
    )


def test_an_export_ends_at_a_blank_line():
    text = "export const meta = {\n  a: 1,\n};\n\nText."
    assert markdown(text) == "Text."


def test_a_fence_closes_at_the_indent_it_opened_at():
    text = "```bash\ncurl x\n ```\n\n## After"
    assert markdown(text) == "```bash\ncurl x\n```\n\n## After (#after)"


def test_headings_after_a_mixed_indent_fence_are_annotated():
    text = "```bash\n# comment\n ```\n\n## After\n\n~~~\n## in tildes\n```\n~~~"
    assert annotate_headings(text).split("\n") == [
        "```bash",
        "# comment",
        " ```",
        "",
        "## After (#after)",
        "",
        "~~~",
        "## in tildes",
        "```",
        "~~~",
    ]


@pytest.mark.parametrize(
    "frontmatter",
    [
        "title: A: B\ndraft: true",  # a colon in a plain value
        "title: [unclosed\ndraft: true",
        "- a list",
    ],
)
def test_invalid_frontmatter_names_the_file(frontmatter: str):
    with pytest.raises(ConversionError, match=r"/repo/page\.mdx: .*frontmatter"):
        markdown(f"---\n{frontmatter}\n---\nBody\n")


def test_empty_frontmatter_is_an_empty_mapping():
    assert split_frontmatter("---\n# only a comment\n---\nBody") == ({}, "Body")


def write_partials(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).write_text(text)
    return root / "page.mdx"


def test_a_nested_missing_partial_names_the_page_and_the_partial(tmp_path: Path):
    page = write_partials(
        tmp_path, {"_outer.mdx": 'import In from "./_in.mdx";\n\n<In />\n'}
    )
    text = 'import Outer from "./_outer.mdx";\n\n<Outer />\n'
    with pytest.raises(ConversionError) as error:
        convert(text, page, tmp_path, MdxOptions())
    message = str(error.value)
    assert message.startswith(f"{page}: partial ./_in.mdx not found")
    assert message.endswith(f"(imported by {(tmp_path / '_outer.mdx').resolve()})")


def test_partials_that_include_each_other_stop_the_conversion(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_a.mdx": "A.\n\n<include>./_b.mdx</include>\n",
            "_b.mdx": "B.\n\n<include>./_a.mdx</include>\n",
        },
    )
    with pytest.raises(ConversionError, match="partials include each other"):
        convert("<include>./_a.mdx</include>", page, tmp_path, MdxOptions())


def test_partials_nested_too_deep_stop_the_conversion(tmp_path: Path):
    files = {f"_{i}.mdx": f"{i}\n\n<include>./_{i + 1}.mdx</include>" for i in range(9)}
    files["_9.mdx"] = "9"
    page = write_partials(tmp_path, files)
    with pytest.raises(ConversionError, match="nest more than 8 deep"):
        convert("<include>./_0.mdx</include>", page, tmp_path, MdxOptions())
    # Eight levels are fine.
    assert convert("<include>./_2.mdx</include>", page, tmp_path, MdxOptions())


def test_an_unused_import_does_not_have_to_resolve(tmp_path: Path):
    page = tmp_path / "page.mdx"
    text = 'import Gone from "./_gone.mdx";\n\nText.'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == "Text."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("export const a = 1;\nText right after.", "Text right after."),
        ("export const a = 1\nText right after.", "Text right after."),
        ("export const meta = {\n  a: 1,\n\n  b: '}',\n};\nText.", "Text."),
        ("export const a =\n  1;\nText.", "Text."),
        (
            "export default function Layout({ children }) {\n"
            "  const x = `{`; // }\n\n  return children;\n}\nText.",
            "Text.",
        ),
        ("export const t = `a\n{\nb`;\nText.", "Text."),
    ],
)
def test_an_export_ends_where_its_statement_ends(text: str, expected: str):
    assert markdown(text) == expected


def test_an_export_with_open_brackets_ends_at_a_blank_line():
    assert markdown("export const a = {\nb: 1\n\nText.") == "Text."


def test_an_import_right_after_an_export_is_read(tmp_path: Path):
    (tmp_path / "_p.mdx").write_text("Partial text.")
    text = 'export const a = 1;\nimport P from "./_p.mdx";\n\n<P />'
    page = tmp_path / "page.mdx"
    assert convert(text, page, tmp_path, MdxOptions()).markdown == "Partial text."


def test_prose_that_starts_like_a_named_import_is_kept():
    text = "import {\n  a list of words\n\nMore text."
    assert markdown(text) == text


def test_inline_code_at_the_start_of_a_line_is_not_a_fence():
    text = "```foo``` is a code span.\n\n## After"
    assert markdown(text) == "```foo``` is a code span.\n\n## After (#after)"


def test_an_empty_frontmatter_block_is_removed():
    assert split_frontmatter("---\n---\nBody") == ({}, "Body")
    assert split_frontmatter("---\n---") == ({}, "")


def test_a_byte_order_mark_before_the_frontmatter_is_ignored():
    assert split_frontmatter("\ufeff---\ntitle: A\n---\nBody") == (
        {"title": "A"},
        "Body",
    )
    assert split_frontmatter("\ufeffBody") == ({}, "Body")


def test_frontmatter_without_a_closing_line_names_the_file():
    with pytest.raises(ConversionError, match=r"/repo/page\.mdx: .*no closing ---"):
        markdown("---\ntitle: A\ndraft: true\n\nBody\n")


@pytest.mark.parametrize(
    "comment",
    [
        "{/* <include>./_gone.mdx</include> */}",
        "<!-- <include>./_gone.mdx</include> -->",
        "{/*\n<Gone />\n*/}",
        "<!-- <Gone /> -->",
    ],
)
def test_a_partial_in_a_comment_is_not_read(tmp_path: Path, comment: str):
    page = write_partials(tmp_path, {"_part.mdx": f"Part.\n\n{comment}\n\nPart end."})
    text = f'import Gone from "./_gone.mdx";\n\nGood prose.\n\n{comment}\n\n<include>./_part.mdx</include>'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "Good prose.\n\nPart.\n\nPart end."
    )
    # Outside the comment, the same reference has to resolve.
    live = comment.removeprefix("{/*").removeprefix("<!--")
    live = live.removesuffix("*/}").removesuffix("-->")
    with pytest.raises(ConversionError, match=r"_gone\.mdx not found"):
        convert(
            f'import Gone from "./_gone.mdx";\n\n{live}', page, tmp_path, MdxOptions()
        )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Brackets and continuations in comments do not count.
        (
            "export const meta = 1; /* ( */\nProse line.\n\nMore.",
            "Prose line.\n\nMore.",
        ),
        ("export const a = {\n  /* } */\n  b: 1,\n};\nText.", "Text."),
        ("export const a = 1; // note:\nProse line.", "Prose line."),
        ("export const a = 1 // one, two,\nProse line.", "Prose line."),
        ("export const a = 1; // +\nProse line.", "Prose line."),
        ("export const a =\n  // the answer\n  42;\nText.", "Text."),
        # A line that starts with an operator goes on with the statement.
        ("export const f = cond\n  ? 1\n  : 2;\nText.", "Text."),
        ("export const x = list\n  .filter(Boolean)\n  .map(String);\nText.", "Text."),
        ("export const ok = a\n  && b\n  || c;\nText.", "Text."),
        # An apostrophe in JSX text is not a string.
        ("export const X = () => <p>Don't {\n  name\n}</p>;\nText.", "Text."),
        # Prose that follows an export is kept, whatever it starts with.
        ("export const a = 1\n:::note\nNoted.\n:::", "**Note:** Noted."),
        ("export const a = 1\n- an item", "- an item"),
    ],
)
def test_an_export_ends_after_its_comments_and_continuations(text: str, expected: str):
    assert markdown(text) == expected


def test_an_import_after_an_export_with_a_comment_is_read(tmp_path: Path):
    (tmp_path / "_p.mdx").write_text("Partial text.")
    text = 'export const a = 1 // one, two,\nimport P from "./_p.mdx";\n\n<P />'
    page = tmp_path / "page.mdx"
    assert convert(text, page, tmp_path, MdxOptions()).markdown == "Partial text."


def test_a_partial_that_ends_inside_a_fence_closes_it(tmp_path: Path):
    page = write_partials(tmp_path, {"_run.mdx": "```bash\necho hi\n"})
    text = "<include>./_run.mdx</include>\n\n## Real heading\n\nText."
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "```bash\necho hi\n```\n\n## Real heading (#real-heading)\n\nText."
    )


def test_a_partial_that_starts_with_a_fence_after_a_list_marker(tmp_path: Path):
    page = write_partials(tmp_path, {"_q.mdx": "```bash\necho hi\n```"})
    text = 'import Q from "./_q.mdx";\n\n1. <Q />\n2. Then this.\n\n## After\n\nText.'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "1.\n   ```bash\n   echo hi\n   ```\n2. Then this.\n\n## After (#after)\n\nText."
    )


COMMENTED_FENCE = """Before.

{/* An unfinished example:
```sql
SELECT secret FROM draft;
*/}

## Published

After.

<!--
~~~
old
-->

`{/*` and ``<!--`` in inline code are text.

```js
// {/* a comment marker in code is code
const x = 1;
```"""

COMMENTED_FENCE_OUTPUT = """Before.

## Published (#published)

After.

`{/*` and ``<!--`` in inline code are text.

```js
// {/* a comment marker in code is code
const x = 1;
```"""


def test_a_fence_in_a_comment_is_part_of_the_comment(tmp_path: Path):
    page = write_partials(tmp_path, {"_part.mdx": COMMENTED_FENCE})
    assert convert(COMMENTED_FENCE, page, tmp_path, MdxOptions()).markdown == (
        COMMENTED_FENCE_OUTPUT
    )
    text = "Intro.\n\n<include>./_part.mdx</include>\n\n## Last\n\nEnd."
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        f"Intro.\n\n{COMMENTED_FENCE_OUTPUT}\n\n## Last (#last)\n\nEnd."
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "export const meta = 1; /* several\nlines */\n## Keep this heading\n\nBody.",
            "## Keep this heading (#keep-this-heading)\n\nBody.",
        ),
        (
            "export const meta = {\n  a: 1,\n}; /* one\n  two\n*/\nKept text.",
            "Kept text.",
        ),
        # A comment inside a statement that is not complete still continues it.
        ("export const a = /* the\nanswer */\n  42;\nText.", "Text."),
    ],
)
def test_a_trailing_block_comment_ends_with_its_export(text: str, expected: str):
    assert markdown(text) == expected


def test_an_import_after_an_export_with_a_trailing_comment_is_read(tmp_path: Path):
    (tmp_path / "_p.mdx").write_text("Partial text.")
    text = 'export const a = 1; /* a\nnote */\nimport P from "./_p.mdx";\n\n<P />'
    page = tmp_path / "page.mdx"
    assert convert(text, page, tmp_path, MdxOptions()).markdown == "Partial text."


def test_text_after_a_partial_that_ends_with_a_fence_goes_on_the_next_line(
    tmp_path: Path,
):
    page = write_partials(tmp_path, {"_code.mdx": "```sql\nSELECT 1;\n```"})
    text = (
        'import Code from "./_code.mdx";\n\n<Code /> then continue.\n\n'
        "- Item\n\n  <Code />, and more.\n\n## Next\n\nText."
    )
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "```sql\nSELECT 1;\n```\n then continue.\n\n"
        "- Item\n\n  ```sql\n  SELECT 1;\n  ```\n  , and more.\n\n"
        "## Next (#next)\n\nText."
    )


# Partial props. Characterization: what inlining a partial does today, which
# passing props must keep.


def test_a_partial_with_attributes_is_inlined_wherever_it_is_used(tmp_path: Path):
    page = write_partials(tmp_path, {"_part.mdx": "Shared text for {C.PG}."})
    text = (
        'import Part from "./_part.mdx";\n\n<Part kind="a" />\n\n'
        "- Item\n\n  <Part flag count={3} />\n\nEnd <Part/>"
    )
    options = MdxOptions(variables={"{C.PG}": "PostgreSQL"})
    assert convert(text, page, tmp_path, options).markdown == (
        "Shared text for PostgreSQL.\n\n- Item\n\n  Shared text for PostgreSQL.\n\n"
        "End Shared text for PostgreSQL."
    )


def test_an_image_with_prop_attributes_is_dropped_with_its_tag(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_shots.mdx": (
                "Open the backups.\n\n"
                "<ThemeImage light={props.retentionScreenshotLight} "
                'dark={props.retentionScreenshotDark} alt="Backups" />\n\n'
                "Pick a period."
            ),
        },
    )
    text = 'import Shots from "./_shots.mdx";\n\n<Shots />'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "Open the backups.\n\nPick a period."
    )


def test_props_in_code_are_left_alone(tmp_path: Path):
    code = "Use `{props.fluid ? 1 : 2}`.\n\n```jsx\n{props.fluid && <A />}\n```"
    page = write_partials(tmp_path, {"_code.mdx": code})
    text = 'import Code from "./_code.mdx";\n\n<Code fluid />'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == code


def test_a_nested_partial_with_attributes_is_inlined(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_outer.mdx": (
                'import Inner from "./_inner.mdx";\n\nOuter.\n\n'
                "<Inner shot={props.shot} heading />\n"
            ),
            "_inner.mdx": "Inner text.",
        },
    )
    text = 'import Outer from "./_outer.mdx";\n\n<Outer shot="a.png" />'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "Outer.\n\nInner text."
    )


# Partial props: a page's attributes reach the partial it inlines.

IP_ALLOW_LIST = (
    "Restrict access without the need for a "
    '<a href={props.vpcHref ?? "/security/vpc"}>Virtual Private Cloud</a>. More.'
)


def test_a_prop_or_its_default_fills_an_attribute(tmp_path: Path):
    page = write_partials(tmp_path, {"_ip.mdx": IP_ALLOW_LIST})
    head = 'import Ip from "./_ip.mdx";\n\n'
    expected = (
        "Restrict access without the need for a "
        '<a href="{}">Virtual Private Cloud</a>. More.'
    )
    assert convert(f"{head}<Ip />", page, tmp_path, MdxOptions()).markdown == (
        expected.format("/security/vpc")
    )
    text = f'{head}<Ip vpcHref="/security/privatelink" />'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        expected.format("/security/privatelink")
    )


def test_a_prop_in_prose_is_replaced(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_policy.mdx": (
                "<h2>\n  Set a {props.policyType} policy on a\n  continuous aggregate\n"
                "</h2>\n\nSee {props.count} {props.unit}s{props.missing}."
            ),
        },
    )
    text = (
        'import Policy from "./_policy.mdx";\n\n'
        '<Policy policyType="retention" count={3} unit={"day"} />'
    )
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "## Set a retention policy on a continuous aggregate "
        "(#set-a-retention-policy-on-a-continuous-aggregate)\n\nSee 3 days."
    )


BILLING = """- **Compute**: {props.fluid ? <>billed by the minute on Fluid {C.SERVICE}s.</> : <>billed by the hour.</>}
- **Storage**: {props.fluid ? <>The storage holds up to 128 TB on Fluid. It is metered
  per minute.</> : <>The storage holds up to 64 TB
  (typically 80-100 TB uncompressed) data.</>} You pay less.

Backups are kept for 14 days{props.fluid && <>, 3 days on Fluid {C.SERVICE}s</>}.{!props.fluid && <> Fluid is not used.</>}

|Writes|99.9% uptime SLA{props.fluid ? ' on Standard services' : ''}.|
|Reads|{props.fluid ? <ul><li><strong>Fluid</strong>: not available</li></ul> : <>Possible, but use a <a href="../read-scaling">read replica</a>.</>}|

{props.fluid ? 'On Standard services, HA replicas' : "HA replicas"} have their own address."""


def test_conditionals_keep_the_branch_their_props_choose(tmp_path: Path):
    page = write_partials(tmp_path, {"_billing.mdx": BILLING})
    options = MdxOptions(variables={"{C.SERVICE}": "service"})
    head = 'import Billing from "./_billing.mdx";\n\n'
    assert convert(f"{head}<Billing fluid />", page, tmp_path, options).markdown == (
        "- **Compute**: billed by the minute on Fluid services.\n"
        "- **Storage**: The storage holds up to 128 TB on Fluid. It is metered\n"
        "  per minute. You pay less.\n\n"
        "Backups are kept for 14 days, 3 days on Fluid services.\n\n"
        "|Writes|99.9% uptime SLA on Standard services.|\n"
        "|Reads|<ul><li><strong>Fluid</strong>: not available</li></ul>|\n\n"
        "On Standard services, HA replicas have their own address."
    )
    assert convert(f"{head}<Billing />", page, tmp_path, options).markdown == (
        "- **Compute**: billed by the hour.\n"
        "- **Storage**: The storage holds up to 64 TB\n"
        "  (typically 80-100 TB uncompressed) data. You pay less.\n\n"
        "Backups are kept for 14 days. Fluid is not used.\n\n"
        "|Writes|99.9% uptime SLA.|\n"
        '|Reads|Possible, but use a <a href="../read-scaling">read replica</a>.|\n\n'
        "HA replicas have their own address."
    )


FORK_SERVICES = """import ForksVsBranches from "./_forks-vs-branches.mdx";

Fork a service.{props.fluid && <> On Fluid, <a href="/branches">branches</a> are faster.</>}

{props.fluid && <ForksVsBranches heading />}

Done."""

FORKS_VS_BRANCHES = """{props.heading && <h3 id="forks-and-branches">Forks and branches</h3>}

{props.heading && <p>Fluid {C.SERVICE}s offer a lighter copy. A branch shares the {C.SERVICE}'s storage.</p>}

| | Fork | Branch |
|-|-|-|
| Ready | Hours | Minutes |"""


def test_a_conditional_partial_gets_the_props_its_tag_passes(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_fork-services.mdx": FORK_SERVICES,
            "_forks-vs-branches.mdx": FORKS_VS_BRANCHES,
        },
    )
    options = MdxOptions(variables={"{C.SERVICE}": "service"})
    head = 'import Forks from "./_fork-services.mdx";\n\n'
    table = "| | Fork | Branch |\n|-|-|-|\n| Ready | Hours | Minutes |"
    assert convert(f"{head}<Forks fluid />", page, tmp_path, options).markdown == (
        'Fork a service. On Fluid, <a href="/branches">branches</a> are faster.\n\n'
        "### Forks and branches (#forks-and-branches)\n\n"
        "<p>Fluid services offer a lighter copy. A branch shares the service's "
        f"storage.</p>\n\n{table}\n\nDone."
    )
    assert convert(f"{head}<Forks />", page, tmp_path, options).markdown == (
        "Fork a service.\n\nDone."
    )
    # The partial used on its own, without the heading prop.
    text = 'import F from "./_forks-vs-branches.mdx";\n\n<F />'
    assert convert(text, page, tmp_path, options).markdown == table


def test_a_partial_forwards_its_props_to_the_partial_it_chooses(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_overview.mdx": (
                'import Intro from "./_intro.mdx";\n\n'
                "<Intro aws={props.aws} azure={props.azure} />"
            ),
            "_intro.mdx": (
                'import TypesAws from "./_types-aws.mdx";\n'
                'import TypesAzure from "./_types-azure.mdx";\n\n'
                "Each user is a <a href={props.azure ? "
                '"/azure/members" : "/aws/members"}>member</a>.\n\n'
                "{props.azure ? <TypesAzure /> : <TypesAws aws={props.aws} />}"
            ),
            "_types-aws.mdx": (
                "{props.aws ? <>Cloud on AWS</> : <>Cloud</>} offers Fluid."
                "{!props.aws && <> Available on AWS only.</>}"
            ),
            "_types-azure.mdx": "Azure offers Standard.",
        },
    )
    head = 'import Overview from "./_overview.mdx";\n\n'

    def run(tag: str) -> str:
        return convert(head + tag, page, tmp_path, MdxOptions()).markdown

    assert run("<Overview aws />") == (
        'Each user is a <a href="/aws/members">member</a>.\n\n'
        "Cloud on AWS offers Fluid."
    )
    assert run("<Overview azure={true} />") == (
        'Each user is a <a href="/azure/members">member</a>.\n\nAzure offers Standard.'
    )
    assert run("<Overview aws={false} />") == (
        'Each user is a <a href="/aws/members">member</a>.\n\n'
        "Cloud offers Fluid. Available on AWS only."
    )


def test_a_prop_passes_its_value_to_a_component(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_cards.mdx": (
                '<Card title={props.title} href={props.href ?? "/default"}>'
                "Read {props.title}.</Card>"
            ),
        },
    )
    text = 'import Cards from "./_cards.mdx";\n\n<Cards title="Hypertables" />'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        "- [Hypertables](/default): Read Hypertables."
    )


@pytest.mark.parametrize(
    "expression",
    [
        "{props.fluid.enabled}",
        "{props.items.map((i) => <li>{i}</li>)}",
        '{props.a || "b"}',
        "{props.n + 1}",
        "{props.fluid ? <>open</>}",
        "{props.fluid && <>unclosed}",
        "{props}",
        "{format(props.value)}",
        "<a href={props.base + '/x'}>x</a>",
        "{props.fluid && <><br></>}",
    ],
)
def test_an_expression_that_cannot_be_read_stops_the_conversion(
    tmp_path: Path, expression: str
):
    page = write_partials(tmp_path, {"_part.mdx": f"Before.\n\n{expression}\n\nAfter."})
    text = 'import Part from "./_part.mdx";\n\n<Part fluid />'
    with pytest.raises(ConversionError) as error:
        convert(text, page, tmp_path, MdxOptions())
    message = str(error.value)
    assert message.startswith(f"{page}: ")
    assert str((tmp_path / "_part.mdx").resolve()) in message


def test_a_kept_branch_reads_the_props_inside_it(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_nested.mdx": (
                "Billed{props.fluid && <> by the {props.unit ?? 'hour'}"
                "{props.cap ? <> up to {props.cap} CPU</> : null}</>}."
            ),
        },
    )
    head = 'import Nested from "./_nested.mdx";\n\n'

    def run(tag: str) -> str:
        return convert(head + tag, page, tmp_path, MdxOptions()).markdown

    assert run("<Nested />") == "Billed."
    assert run("<Nested fluid />") == "Billed by the hour."
    assert run('<Nested fluid unit="minute" cap={32} />') == (
        "Billed by the minute up to 32 CPU."
    )


def test_a_partial_tag_that_cannot_be_read_stops_the_conversion(tmp_path: Path):
    page = write_partials(tmp_path, {"_part.mdx": "Partial text."})
    text = 'import Part from "./_part.mdx";\n\n<Part {...shared} />'
    with pytest.raises(ConversionError, match=r"page\.mdx: cannot read the tag"):
        convert(text, page, tmp_path, MdxOptions())


def test_a_page_has_no_props(tmp_path: Path):
    page = tmp_path / "page.mdx"
    text = "A{props.fluid && <> B</>}{props.name} C."
    assert convert(text, page, tmp_path, MdxOptions()).markdown == "A C."
    with pytest.raises(ConversionError, match=r"page\.mdx: .*props\.x\.y"):
        convert("{props.x.y}", page, tmp_path, MdxOptions())


# Partial props: parser forms and truthiness.


def props_markdown(tmp_path: Path, partial: str, tag: str, **options) -> str:
    page = write_partials(tmp_path, {"_part.mdx": partial})
    text = f'import Part from "./_part.mdx";\n\n{tag}'
    return convert(text, page, tmp_path, MdxOptions(**options)).markdown


@pytest.mark.parametrize(
    ("partial", "tag", "expected"),
    [
        ("{(props.a) && (<>A</>)}.", "<Part a />", "A."),
        ("{!!props.a ? 'yes' : 'no'}", '<Part a="x" />', "yes"),
        ("{!!props.a ? 'yes' : 'no'}", "<Part />", "no"),
        ("{props.a ? 'A' : props.b ? 'B' : 'C'}", "<Part b />", "B"),
        ("{props.a ? 'A' : props.b ? 'B' : 'C'}", "<Part />", "C"),
        ("[{props.n && <>A</>}]", "<Part n={0} />", "[0]"),
        ("[{props.n ?? 5}]", "<Part n={0} />", "[0]"),
        ("[{props.s && <>A</>}]", '<Part s="" />', "[]"),
        ("[{props.s ?? 'd'}]", '<Part s="" />', "[]"),
        ("[{props.x ?? 'd'}]", "<Part x={null} />", "[d]"),
        ("[{props.x ?? 'd'}]", "<Part x={undefined} />", "[d]"),
        (
            "A{props.a && <> B</>}.\r\nNext {props.b}.\r\n",
            '<Part a b="c" />',
            "A B.\nNext c.",
        ),
    ],
)
def test_props_expression_forms(tmp_path: Path, partial: str, tag: str, expected: str):
    assert props_markdown(tmp_path, partial, tag) == expected


def test_a_variable_passed_as_a_prop_is_forwarded(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_outer.mdx": 'import Q from "./_q.mdx";\n\n<Q t={props.t} />',
            "_q.mdx": "Runs on {props.t}.",
        },
    )
    text = 'import Outer from "./_outer.mdx";\n\n<Outer t={C.PG} />'
    options = MdxOptions(variables={"{C.PG}": "Postgres"})
    assert convert(text, page, tmp_path, options).markdown == "Runs on Postgres."


def test_two_uses_on_a_line_get_their_own_props(tmp_path: Path):
    assert props_markdown(
        tmp_path, "[{props.x}]", '<Part x="1" /> and <Part x="2" />'
    ) == ("[1] and [2]")


def test_an_attribute_value_takes_the_quote_it_does_not_hold(tmp_path: Path):
    partial = "<a title={props.t}>x</a>"
    assert props_markdown(tmp_path, partial, "<Part t={'say \"hi\"'} />") == (
        "<a title='say \"hi\"'>x</a>"
    )
    with pytest.raises(ConversionError, match="both quote characters"):
        props_markdown(tmp_path, partial, "<Part t={'it\\'s \"x\"'} />")


def test_an_unreadable_expression_in_a_branch_not_kept_still_stops(tmp_path: Path):
    with pytest.raises(ConversionError, match="cannot read"):
        props_markdown(tmp_path, "{props.a ? <>A</> : <>{props.b.c}</>}", "<Part a />")


# Partial props: review fixes.


def test_an_explicit_false_is_forwarded_as_false(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_outer.mdx": (
                'import Inner from "./_inner.mdx";\n\n'
                '<Inner x={props.x} />\n\n<a hidden={props.x} href="/a">a</a>'
            ),
            "_inner.mdx": "[{props.x ?? 'fallback'}]",
        },
    )
    text = 'import Outer from "./_outer.mdx";\n\n<Outer x={false} />'
    # A false HTML attribute is left out of the final tag.
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        '[]\n\n<a href="/a">a</a>'
    )


@pytest.mark.parametrize(
    "partial",
    [
        "<Card title={`Hello ${props.name}`}>Body</Card>",
        "<a href={`/p/${props.name}`}>link</a>",
        "{things.map(() => <p>{props.name}</p>)}",
        "{flag ? <>A {props.name}</> : <>B</>}",
        "{flag ? <p>it's {props.name}</p> : null}",
    ],
)
def test_props_in_an_expression_that_cannot_be_read_stop_the_run(
    tmp_path: Path, partial: str
):
    with pytest.raises(ConversionError, match="cannot read"):
        props_markdown(tmp_path, partial, '<Part name="x" />')


@pytest.mark.parametrize(
    ("partial", "tag"),
    [
        ("Value: {props.x}", "<Part x={compute()} />"),
        ("Value: {props.x}", "<Part x={someVar} />"),
        ("{props.x && <>shown</>}", "<Part x={!true} />"),
        ("{props.x ? 'a' : 'b'}", "<Part x={isFluid} />"),
        ("<a href={props.x}>a</a>", "<Part x={someVar} />"),
    ],
)
def test_a_prop_whose_value_is_not_known_stops_the_run(
    tmp_path: Path, partial: str, tag: str
):
    with pytest.raises(ConversionError, match="not known"):
        props_markdown(tmp_path, partial, tag)


def test_an_unknown_prop_value_can_be_forwarded_to_a_component(tmp_path: Path):
    partial = "Before.\n\n<ThemeImage light={props.shot} alt='x' />\n\nAfter."
    assert props_markdown(tmp_path, partial, "<Part shot={imgShot} />") == (
        "Before.\n\nAfter."
    )


@pytest.mark.parametrize(
    "text",
    [
        "Visit props.example.com today.",
        "The component reads props.children.",
    ],
)
def test_props_in_prose_are_text(text: str):
    assert markdown(text) == text


def test_a_prop_value_that_mentions_props_is_text(tmp_path: Path):
    assert props_markdown(tmp_path, "{props.note}", '<Part note="see props.x" />') == (
        "see props.x"
    )


def test_an_expression_after_an_equals_sign_in_prose_is_text(tmp_path: Path):
    assert props_markdown(tmp_path, "Set key={props.x} now.", '<Part x="v" />') == (
        "Set key=v now."
    )
    assert props_markdown(tmp_path, "Set key={props.x} now.", "<Part />") == (
        "Set key= now."
    )


def test_spaces_around_an_attribute_equals_sign(tmp_path: Path):
    partial = '<a href = {props.x ?? "/a b"}>a</a>'
    assert props_markdown(tmp_path, partial, "<Part />") == '<a href="/a b">a</a>'
    assert props_markdown(tmp_path, "[{props.x}]", '<Part x = "v" />') == "[v]"


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ('<Part x="{false}" />', "[{false}]"),
        ('<Part x="{3}" />', "[{3}]"),
        ('<Part x={"a\\"b"} />', '[a"b]'),
        ("<Part x={'a\\\\'} />", "[a\\]"),
        ('<Part x={"\\u00e9t\\u00e9"} />', "[été]"),
    ],
)
def test_quoted_and_braced_attribute_values(tmp_path: Path, tag: str, expected: str):
    assert props_markdown(tmp_path, "[{props.x}]", tag) == expected


def test_an_unsupported_string_escape_stops_the_run(tmp_path: Path):
    with pytest.raises(ConversionError):
        props_markdown(tmp_path, "[{props.x}]", '<Part x={"\\q"} />')


def test_an_escaped_backslash_closes_a_string_in_a_branch(tmp_path: Path):
    partial = '{props.a && <Card title={"\\\\"} href="/c">Body</Card>}'
    assert props_markdown(tmp_path, partial, "<Part a />") == "- [\\](/c): Body"


def test_a_component_attribute_string_is_decoded():
    assert markdown('<Card title={"a\\"b"} href="/c">Body</Card>') == (
        '- [a"b](/c): Body'
    )


def test_a_fragment_closed_with_a_space(tmp_path: Path):
    assert props_markdown(tmp_path, "{props.a && <>A</ >}.", "<Part a />") == "A."


@pytest.mark.xfail(
    strict=True,
    reason="Code spans are masked one line at a time. Masking them across lines "
    "changes 5 real pages, where a stray backtick pairs with one lines later.",
)
def test_props_in_a_multi_line_code_span_are_left_alone(tmp_path: Path):
    partial = "Write `<P\n{props.x}\n/>` in MDX."
    assert props_markdown(tmp_path, partial, '<Part x="v" />') == partial


# Partial props: final fixes.


@pytest.mark.parametrize(
    "partial",
    [
        "<Card title={props.x}>body</Card>",
        "<Callout title={props.x}>body</Callout>",
    ],
)
def test_an_unknown_prop_value_cannot_reach_a_rendered_attribute(
    tmp_path: Path, partial: str
):
    with pytest.raises(ConversionError, match="not known"):
        props_markdown(tmp_path, partial, "<Part x={getTitle()} />")


def test_an_unknown_prop_value_cannot_reach_a_component_without_a_handler(
    tmp_path: Path,
):
    partial = "<Widget src={props.x}>Kept text.</Widget>"
    with pytest.raises(ConversionError, match="no handler"):
        props_markdown(tmp_path, partial, "<Part x={img} />")


def test_an_unknown_prop_value_with_a_default_stops_the_run(tmp_path: Path):
    with pytest.raises(ConversionError, match="not known"):
        props_markdown(
            tmp_path, "<ThemeImage light={props.x ?? 'd'} />", "<Part x={f()} />"
        )


def test_an_operand_that_is_not_used_needs_no_value(tmp_path: Path):
    partial = "[{props.show && (props.x ? 'yes' : 'no')}]"
    assert props_markdown(tmp_path, partial, "<Part x={someVar} />") == "[]"
    partial = "[{props.show ? props.x && 'a' : 'b'}]"
    assert props_markdown(tmp_path, partial, "<Part x={someVar} />") == "[b]"
    # The syntax of an operand that is not used is still read.
    with pytest.raises(ConversionError, match="cannot read"):
        props_markdown(tmp_path, "{props.show && props.x.y}", "<Part />")


@pytest.mark.parametrize(
    ("partial", "tag"),
    [
        ("<Card title = {`Hello ${props.x}`} href='/a'>Hi</Card>", '<Part x="v" />'),
        ("[{props.x}]", "<Part x={`Hello ${name}`} />"),
        ("<Card title={`Hello ${name}`} href='/a'>Hi</Card>", "<Part />"),
    ],
)
def test_an_interpolated_template_is_never_published(
    tmp_path: Path, partial: str, tag: str
):
    with pytest.raises(ConversionError, match="template"):
        props_markdown(tmp_path, partial, tag)


def test_a_template_with_variables_or_no_interpolation_is_text(tmp_path: Path):
    partial = "<Card title = {`Run ${C.PG}`} href='/a'>Hi</Card> [{props.x}]"
    options = {"variables": {"${C.PG}": "Postgres"}}
    assert props_markdown(tmp_path, partial, "<Part x={`plain`} />", **options) == (
        "- [Run Postgres](/a): Hi [plain]"
    )


def test_a_braced_string_that_mentions_props_is_a_string(tmp_path: Path):
    assert props_markdown(tmp_path, "[{props.x}]", '<Part x={"see props.y"} />') == (
        "[see props.y]"
    )
    partial = '<a title={"see props.y"}>a</a> {"props are text"}'
    assert props_markdown(tmp_path, partial, "<Part />") == partial


def test_props_in_a_tag_that_cannot_be_read_stop_the_run(tmp_path: Path):
    with pytest.raises(ConversionError, match="cannot read the attributes"):
        props_markdown(
            tmp_path,
            "<a {...defaults} href={props.url}>more</a>",
            '<Part url="/a b" />',
        )
    # Without props, such a tag is text, as before.
    assert props_markdown(tmp_path, "<a {...d}>more</a>", "<Part />") == (
        "<a {...d}>more</a>"
    )


def test_a_number_in_an_html_attribute_is_quoted(tmp_path: Path):
    page = write_partials(
        tmp_path,
        {
            "_outer.mdx": (
                'import Inner from "./_inner.mdx";\n\n'
                "<td colSpan={props.n}>A</td>\n\n<Inner n={props.n} />"
            ),
            "_inner.mdx": "[{props.n && <>{props.n}</>}]",
        },
    )
    text = 'import Outer from "./_outer.mdx";\n\n<Outer n={4} />'
    assert convert(text, page, tmp_path, MdxOptions()).markdown == (
        '<td colSpan="4">A</td>\n\n[4]'
    )


def test_a_surrogate_pair_escape_is_one_character(tmp_path: Path):
    out = props_markdown(tmp_path, "[{props.x}]", '<Part x={"\\uD83D\\uDE80"} />')
    assert out.encode("utf-8") == "[🚀]".encode()


@pytest.mark.parametrize("escape", ["\\u{110000}", "\\uD83D", "\\uDE80x"])
def test_an_escape_that_is_not_a_character_stops_the_run(tmp_path: Path, escape: str):
    with pytest.raises(ConversionError, match="escape"):
        props_markdown(tmp_path, "[{props.x}]", f'<Part x={{"{escape}"}} />')


def test_a_repeated_attribute_is_read_each_time(tmp_path: Path):
    partial = '<a href={props.x} title={props.x} href="/b">a</a>'
    assert props_markdown(tmp_path, partial, '<Part x="/a" />') == (
        '<a href="/a" title="/a" href="/b">a</a>'
    )


# Partial props: components without a handler, and escapes.

SHOW = "Before.\n\n<Show when={props.cloud}>\n\nCloud only.\n\n</Show>\n\nAfter."


@pytest.mark.parametrize("tag", ["<Part />", "<Part cloud />"])
@pytest.mark.parametrize(
    "partial", [SHOW, SHOW.replace("{props.cloud}", "{!props.cloud}")]
)
def test_a_prop_passed_to_a_component_without_a_handler_stops_the_run(
    tmp_path: Path, partial: str, tag: str
):
    # The converter cannot know what the component does with it.
    with pytest.raises(ConversionError, match="<Show>, which has no handler"):
        props_markdown(tmp_path, partial, tag)


def test_a_handler_decides_what_a_prop_does(tmp_path: Path):
    def show(attrs, inner):
        return inner.strip() if attrs.get("when") is True else ""

    components = {"Show": show}
    assert props_markdown(tmp_path, SHOW, "<Part />", components=components) == (
        "Before.\n\nAfter."
    )
    assert props_markdown(tmp_path, SHOW, "<Part cloud />", components=components) == (
        "Before.\n\nCloud only.\n\nAfter."
    )


@pytest.mark.parametrize(
    "text",
    [
        'Match with {"\\d+"} here.',
        '<pre><code>{"\\q done"}</code></pre>',
        '{"\\`"} and {"\\d"}',
    ],
)
def test_a_string_with_any_escape_in_a_page_is_text(text: str):
    assert markdown(text) == text


def test_a_component_attribute_with_an_unknown_escape_keeps_its_text():
    assert markdown('<Card title={"C:\\dir"} href="/c">x</Card>') == (
        "- [C:\\dir](/c): x"
    )


@pytest.mark.parametrize(
    ("escape", "decoded"),
    [("\\x41", "A"), ("\\/", "/"), ("\\`", "`"), ("\\0", "\0")],
)
def test_more_string_escapes_are_decoded(tmp_path: Path, escape: str, decoded: str):
    out = props_markdown(tmp_path, "[{props.x}]", f'<Part x={{"{escape}"}} />')
    assert out == f"[{decoded}]"


def test_an_escaped_template_interpolation_is_text():
    text = "<Card title={`Set \\${PGHOST} first`} href='/a'>x</Card>"
    assert markdown(text) == "- [Set ${PGHOST} first](/a): x"


def test_a_number_in_a_rendered_component_attribute_is_text(tmp_path: Path):
    partial = "<Card title={props.n} href='/a'>body</Card>"
    assert props_markdown(tmp_path, partial, "<Part n={3} />") == "- [3](/a): body"
