from pathlib import Path

from ingest.markdown_repo.ts_constants import read_object_array, read_string_constants


def test_string_constants_are_read_with_their_interpolations(tmp_path: Path):
    module = tmp_path / "constants.ts"
    module.write_text(
        """/** A comment. */
export const PREFIX = 'Tiger';
export const COMPANY = `${PREFIX} Data`;
export const CLOUD: string = "Tiger Cloud"; // trailing comment
export const SERVICE = `${CLOUD} service`
export const QUOTED = 'it\\'s';
export const SHORT = PREFIX;
export const COUNT = 3;
export const OTHER = notAConstant;
export const LIST = ['a'];
const PRIVATE = 'no';
export const UNKNOWN = `${MISSING} x`;
"""
    )
    assert read_string_constants(module) == {
        "PREFIX": "Tiger",
        "COMPANY": "Tiger Data",
        "CLOUD": "Tiger Cloud",
        "SERVICE": "Tiger Cloud service",
        "QUOTED": "it's",
        "SHORT": "Tiger",
        "UNKNOWN": "${MISSING} x",
    }


def test_an_array_of_objects_is_read_whatever_the_values_hold(tmp_path: Path):
    module = tmp_path / "data.ts"
    module.write_text(
        """import x from "y";
export const items: Item[] = [
  { a: "has , and } and ]", b: { nested: [1, 2] }, c: fn("x"), },
  { 'd': 'it\\'s', "e": `tick`, },
];
export const after = [{ f: "not read" }];
"""
    )
    assert read_object_array(module, "items") == [
        {"a": "has , and } and ]", "b": None, "c": None},
        {"d": "it's", "e": "tick"},
    ]
