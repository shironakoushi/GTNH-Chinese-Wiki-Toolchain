import unittest
from unittest.mock import patch

import wiki


EDIT = {
    "title": "MediaWiki:Common.css", "text": "body { color: black; }",
    "baserevid": 42, "nocreate": 1, "bot": 1, "token": "old",
}
CREDENTIALS = ("Editor", "example-password")
PROTECTED = {"code": "sitecssprotected", "text": "该页面已保护"}


@patch.object(wiki, "BASE", "https://example.org/w/api.php")
class SiteEditTests(unittest.TestCase):
    @patch.object(wiki, "get_csrf", return_value="new")
    @patch.object(wiki, "_post")
    def test_second_error_triggers_reauth_and_preserves_edit(self, post, csrf):
        challenge = {
            "code": "reauthenticate", "text": "需要再次登录",
            "data": {"operation": "editsitejscss"},
        }
        fields = {"elevatedSecurityToken": {"type": "hidden", "value": "challenge-token"}}
        query = {
            "tokens": {"logintoken": "login-token"},
            "authmanagerinfo": {"requests": [{"fields": fields}]},
        }
        post.side_effect = [
            {"errors": [PROTECTED, challenge]},
            {"query": query},
            {"clientlogin": {"status": "PASS"}},
            {"edit": {"newrevid": 43}},
        ]

        result = wiki.submit_edit(EDIT, credentials=CREDENTIALS)
        self.assertEqual(result["edit"]["newrevid"], 43)
        first, info, auth, retry = [call.args[0] for call in post.call_args_list]
        self.assertEqual(first["errorformat"], "plaintext")
        self.assertEqual(info["amireauthenticate"], "editsitejscss")
        self.assertEqual(auth["elevatedSecurityToken"], "challenge-token")
        self.assertEqual(retry, {**first, **EDIT, "token": "new"})

    def test_unrelated_failures_never_resubmit(self):
        conflict = {"code": "editconflict", "text": "编辑冲突"}
        for error in ({"errors": [PROTECTED]}, {"errors": [conflict]}, TimeoutError()):
            with self.subTest(error=error), patch.object(wiki, "_post", side_effect=[error]) as post:
                with self.assertRaises((RuntimeError, TimeoutError)):
                    wiki.submit_edit(EDIT, credentials=CREDENTIALS)
                post.assert_called_once()
