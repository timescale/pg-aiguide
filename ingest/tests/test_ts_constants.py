from pathlib import Path

from ingest.markdown_repo.ts_constants import read_string_constants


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
