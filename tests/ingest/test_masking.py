"""Secret masking (DESIGN.md §4.4). Masking must never change the number of lines."""

from pathlib import Path

import pytest

from legacylens.ingest.masking import REDACTED, mask_secrets

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_connection_string_password_is_masked() -> None:
    line = 'conn.Open "Provider=SQLOLEDB;Data Source=db01;User ID=shop;Password=Sup3rS3cret!;"'

    result = mask_secrets(line)

    assert result.text == (
        f'conn.Open "Provider=SQLOLEDB;Data Source=db01;User ID=shop;Password={REDACTED};"'
    )
    assert result.count == 1


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('"PWD=910904;" _', f'"PWD={REDACTED};" _'),
        ('"driver=MySQL;server=x;uid=u;pwd=p4ss"', f'"driver=MySQL;server=x;uid=u;pwd={REDACTED}"'),
        (
            '\'strConn = "uid=sa;password = hunter 2;"',
            f'\'strConn = "uid=sa;password = {REDACTED};"',
        ),
    ],
)
def test_password_keys_in_any_case_and_in_comments(line: str, expected: str) -> None:
    assert mask_secrets(line).text == expected


def test_password_like_variables_assigned_a_literal_are_masked() -> None:
    source = 'objMail.Password = "mailpass"\nConst API_KEY = "abc123"\nstrSecret = "s"'

    result = mask_secrets(source)

    assert result.text == (
        f'objMail.Password = "{REDACTED}"\nConst API_KEY = "{REDACTED}"\nstrSecret = "{REDACTED}"'
    )
    assert result.count == 3


def test_token_like_literals_are_masked() -> None:
    line = 'key = "sk-live-4f9KqP2xZr8LmN3vB7tY1wQe6Hs0Jd5U"'

    assert mask_secrets(line).text == f'key = "{REDACTED}"'


@pytest.mark.parametrize(
    "line",
    [
        'strSql = strSql & " AND M_PASSWORD = \'" & ChkString(fPassword) & "\'"',
        'strPassword = Request.Form("password")',
        'If strPassword = "" Then',
        'HASH = "428a2f9871374491b5c0fbcfe9b5dba53956c25b59f111f1923f82a4ab1c5ed5"',
        'conn.Open "Provider=SQLOLEDB;Data Source=db01;User ID=shop;"',
    ],
)
def test_things_that_are_not_secrets_are_kept(line: str) -> None:
    result = mask_secrets(line)

    assert result.text == line
    assert result.count == 0


def test_line_count_never_changes_and_multiline_credentials_are_masked() -> None:
    source = (FIXTURES / "vb6" / "ModDb.bas").read_text(encoding="utf-8")

    result = mask_secrets(source)

    assert result.text.count("\n") == source.count("\n")
    assert "s3cr3t-pass" not in result.text
    assert f'& "PWD={REDACTED};"' in result.text
    assert '& "UID=shop;" _' in result.text  # user names are not secrets


def test_password_key_in_code_is_not_a_connection_string() -> None:
    line = 'Password = ChkString(Request.Form("Password"), "SQLString")'

    assert mask_secrets(line).text == line


def test_alphabet_tables_are_not_keys() -> None:
    line = 'base_chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"'

    assert mask_secrets(line).text == line
