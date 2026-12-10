"""全站脚本和样式的编辑再认证。"""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import wiki


EDIT = {
    "title": "MediaWiki:Common.css", "text": "body { color: black; }",
    "baserevid": 42, "nocreate": 1, "bot": 1, "token": "old",
}
CREDENTIALS = ("Editor", "example-password")
PROTECTED = {"code": "sitecssprotected", "text": "该页面已保护"}
CHALLENGE = {"errors": [
    PROTECTED,
    {"code": "reauthenticate", "text": "需要再次登录", "data": {"operation": "editsitejscss"}},
]}
FIELDS = {"query": {
    "tokens": {"logintoken": "login-token"},
    "authmanagerinfo": {"requests": [
        {"fields": {"username": {"type": "string"}}},
        {"fields": {"elevatedSecurityToken": {"type": "hidden", "value": "challenge-token"}}},
    ]},
}}
PASS = {"clientlogin": {"status": "PASS"}}


@patch.object(wiki, "BASE", "https://example.org/w/api.php")
@patch.object(wiki, "get_csrf", return_value="new")
@patch.object(wiki, "_post")
class SiteEditTests(unittest.TestCase):
    def test_second_error_triggers_reauth_and_preserves_edit(self, post, csrf):
        success = {"edit": {"result": "Success", "newrevid": 43}}
        post.side_effect = [CHALLENGE, FIELDS, PASS, success]
        result = wiki.submit_edit(EDIT, credentials=CREDENTIALS)
        self.assertEqual(result, success)
        first, query, auth, retry = [call.args[0] for call in post.call_args_list]
        self.assertEqual(first["errorformat"], "plaintext")
        self.assertEqual(query["assertuser"], "Editor")
        self.assertEqual(query["amireauthenticate"], "editsitejscss")
        self.assertEqual(auth["loginreauthenticate"], query["amireauthenticate"])
        self.assertEqual(auth["elevatedSecurityToken"], "challenge-token")
        self.assertEqual(auth["logintoken"], "login-token")
        self.assertEqual(retry, {**first, "token": "new"})
        self.assertEqual(first["baserevid"], 42)
        self.assertEqual(first["bot"], 1)
        self.assertNotIn("password", retry)
        csrf.assert_called_once()

    def test_repeated_challenge_stops_after_one_retry(self, post, csrf):
        post.side_effect = [CHALLENGE, FIELDS, PASS, CHALLENGE]
        with self.assertRaises(wiki.ReauthenticationError):
            wiki.submit_edit(EDIT, credentials=CREDENTIALS)
        self.assertEqual(post.call_count, 4)

    def test_unrelated_failures_never_resubmit(self, post, csrf):
        other = {"code": "reauthenticate", "text": "需要再次登录", "data": {"operation": "other"}}
        for error in (
            {"errors": [PROTECTED]},
            {"errors": [{"code": "editconflict", "text": "编辑冲突"}]},
            {"errors": [other]},
            TimeoutError(),
        ):
            with self.subTest(error=error):
                post.reset_mock()
                post.side_effect = [error]
                with self.assertRaises((RuntimeError, TimeoutError)):
                    wiki.submit_edit(EDIT, credentials=CREDENTIALS)
                post.assert_called_once()
                csrf.assert_not_called()

    def test_mismatched_account_never_sends_password(self, post, csrf):
        with self.assertRaises(wiki.ReauthenticationError):
            wiki.submit_edit({**EDIT, "assertuser": "AnotherEditor"}, credentials=CREDENTIALS)
        post.assert_not_called()
        csrf.assert_not_called()

    @patch.object(wiki, "_login_credentials", None)
    @patch.object(wiki, "_get", return_value={"query": {"tokens": {"logintoken": "initial"}}})
    def test_replacing_cookie_session_discards_login(self, get, post, csrf):
        post.side_effect = [{"login": {"result": "Success", "lgusername": "Editor"}}, CHALLENGE]
        with redirect_stdout(io.StringIO()):
            wiki.login(*CREDENTIALS)

        with patch.object(wiki, "opener"), self.assertRaises(wiki.ReauthenticationError):
            wiki.submit_edit(EDIT)
        self.assertEqual(post.call_count, 2)

    @patch.object(wiki, "_login_credentials", None)
    @patch.object(wiki, "_get", return_value={"query": {"tokens": {"logintoken": "initial"}}})
    def test_interactive_challenge_stops_batch(self, get, post, csrf):
        post.side_effect = [
            {"login": {"result": "Success", "lgusername": "Editor"}},
            CHALLENGE, FIELDS, {"clientlogin": {"status": "UI"}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("Common.css", "Common.js")]
            for path in paths:
                path.write_text("/* test */", encoding="utf-8")
            args = ["-u", CREDENTIALS[0], "-p", CREDENTIALS[1], "-f", *map(str, paths)]
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(wiki.ReauthenticationError, "UI"):
                wiki._cmd_push(args)
        self.assertEqual(post.call_count, 4)
        csrf.assert_called_once()
