import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
import core
import vault


class CoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"BILI_STUDY_DATA": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_dpapi_is_not_plaintext_and_detects_tampering(self):
        value = {"sessdata": "example-secret-only-for-test"}
        vault.save_private("test.dpapi", value)
        p = Path(self.tmp.name) / "test.dpapi"
        self.assertNotIn(value["sessdata"].encode(), p.read_bytes())
        self.assertEqual(vault.load_private("test.dpapi"), value)
        data = bytearray(p.read_bytes())
        data[-1] ^= 1
        p.write_bytes(data)
        with self.assertRaises(OSError):
            vault.load_private("test.dpapi")

    def test_inputs_and_cdn_boundary(self):
        self.assertEqual(core.normalize_bvid("https://www.bilibili.com/video/BV1Mb411e7re?p=2"), "BV1Mb411e7re")
        for url in ("https://evil.test/video/BV1Mb411e7re", "file:///secret", "BVinvalid"):
            with self.assertRaises(core.BiliError):
                core.normalize_bvid(url)
        self.assertTrue(core.transcript_host("https://aisubtitle.hdslb.com/bfs/subtitle/test.json"))
        for url in ("https://hdslb.com.evil.test/", "http://aisubtitle.hdslb.com/", "https://x:pass@hdslb.com/", "https://hdslb.com:8080/"):
            self.assertFalse(core.transcript_host(url))

    def test_cookies_remain_encoded(self):
        self.assertEqual(core.parse_cookies(["SESSDATA=a%2Cb; Path=/; Secure", "DedeUserID=123; Path=/", "other=ignored"]), {"sessdata": "a%2Cb", "dedeuserid": "123"})

    def test_time_window_and_pagination(self):
        seg = [{"from": 0, "to": 10, "text": "first"}, {"from": 10, "to": 20, "text": "second"}, {"from": 20, "to": 30, "text": "third"}]
        a = core.slice_segments(seg, 5, 25, 0, 2)
        self.assertEqual(a["next_offset"], 2)
        b = core.slice_segments(seg, 5, 25, a["next_offset"], 2)
        self.assertEqual(b["segments"], [seg[2]])
        self.assertIsNone(b["next_offset"])
        self.assertEqual(core.slice_segments(seg, 10, 20, 0, 10)["segments"], [seg[1]])

    async def test_errors_never_echo_network_exception_contents(self):
        async def bad():
            raise RuntimeError("SESSDATA=do-not-leak; https://example.test/?ticket=secret")
        result = await core.safe_call(bad)
        self.assertNotIn("do-not-leak", json.dumps(result))
        self.assertNotIn("ticket", json.dumps(result))

    async def test_current_qr_domain_is_supported_and_offsite_is_rejected(self):
        for host in ("passport.bilibili.com", "account.bilibili.com"):
            data = {"url": f"https://{host}/h5/account-h5/auth/scan-web?key=test", "qrcode_key": "test-key"}
            with patch.object(core, "api_get", AsyncMock(return_value=(data, {}))):
                result = await core.login_start()
            self.assertTrue(Path(result["qr_image"]).exists())
        data = {"url": "https://bilibili.com.evil.test/scan", "qrcode_key": "test-key"}
        with patch.object(core, "api_get", AsyncMock(return_value=(data, {}))):
            with self.assertRaises(core.BiliError):
                await core.login_start()

    async def test_login_only_saves_complete_credentials_and_never_returns_them(self):
        vault.save_private("pending.dpapi", {"id": "test", "key": "test-key", "created": __import__("time").time()})
        headers = __import__("httpx").Headers([("set-cookie", "SESSDATA=test-secret; Secure"), ("set-cookie", "bili_jct=test-csrf; Secure"), ("set-cookie", "DedeUserID=123; Secure"), ("set-cookie", "buvid3=test-device; Secure")])
        with patch.object(core, "api_get", AsyncMock(return_value=({"code": 0, "url": "https://example.test/?ticket=secret"}, headers))):
            result = await core.login_poll("test")
        self.assertEqual(result["state"], "ok")
        self.assertNotIn("test-secret", json.dumps(result))
        self.assertNotIn("ticket", json.dumps(result))
        self.assertEqual(vault.load_private("credential.dpapi")["dedeuserid"], "123")
        self.assertFalse((Path(self.tmp.name) / "pending.dpapi").exists())

    async def test_incomplete_login_does_not_replace_account(self):
        vault.save_private("pending.dpapi", {"id": "test", "key": "test-key", "created": __import__("time").time()})
        with patch.object(core, "api_get", AsyncMock(return_value=({"code": 0}, __import__("httpx").Headers()))):
            with self.assertRaises(core.BiliError):
                await core.login_poll("test")
        self.assertIsNone(vault.load_private("credential.dpapi"))

    async def test_page_selection_and_missing_subtitles(self):
        fake = AsyncMock()
        fake.get_info.return_value = {"title": "test", "pages": [{"cid": 111}, {"cid": 222}]}
        fake.get_subtitle.return_value = {"subtitles": []}
        with patch.object(core, "credential", return_value=type("Cred", (), {"dedeuserid": "test"})()), patch.object(core.video, "Video", return_value=fake):
            result = await core.subtitles("BV1Mb411e7re", page=2)
        fake.get_subtitle.assert_awaited_once_with(cid=222)
        self.assertEqual(result["status"], "no_subtitles")
        self.assertNotIn("segments", result)

    async def test_post_comment_uses_video_aid_and_requires_login(self):
        with self.assertRaises(core.BiliError):
            await core.post_comment("BV1Mb411e7re", "hello")
        fake_video = AsyncMock()
        fake_video.get_info.return_value = {"aid": 123}
        with patch.object(core, "credential", return_value=object()), patch.object(core.video, "Video", return_value=fake_video), patch.object(core.comment, "send_comment", AsyncMock(return_value={"rpid": 456})) as send:
            result = await core.post_comment("BV1Mb411e7re", "hello")
        self.assertEqual(result["comment_id"], 456)
        self.assertEqual(send.await_args.kwargs["oid"], 123)
        with self.assertRaises(core.BiliError):
            await core.post_comment("BV1Mb411e7re", " ")

    async def test_mentions_preserve_comment_ids_for_direct_replies(self):
        raw = {"items": [{
            "id": 99,
            "user": {"mid": 123, "nickname": "梣荃"},
            "item": {"business_id": 1, "subject_id": 456, "source_id": 789,
                      "root_id": 789, "title": "视频", "source_content": "@我"},
            "at_time": 1000,
        }]}
        with patch.object(core, "credential", return_value=object()), \
             patch.object(core.session, "get_at", AsyncMock(return_value=raw)), \
             patch.object(core, "aid2bvid", return_value="BV1Mb411e7re"):
            result = await core.mentions(1)
        self.assertEqual(result["items"][0]["rpid"], 789)
        self.assertEqual(result["items"][0]["root_id"], 789)
        self.assertEqual(result["items"][0]["mid"], 123)

    async def test_comments_preserve_reply_ids(self):
        fake_video = AsyncMock()
        fake_video.get_info.return_value = {"aid": 123}
        raw = {"replies": [{"rpid": 456, "root": 456, "rcount": 2,
                             "member": {"mid": 7, "uname": "u"},
                             "content": {"message": "hello"}, "like": 3}]}
        with patch.object(core, "credential", return_value=object()), \
             patch.object(core.video, "Video", return_value=fake_video), \
             patch.object(core.comment, "get_comments", AsyncMock(return_value=raw)):
            result = await core.comments("BV1Mb411e7re", 1)
        self.assertEqual(result["items"][0]["rpid"], 456)
        self.assertEqual(result["items"][0]["root_id"], 456)
        self.assertEqual(result["items"][0]["reply_count"], 2)

    async def test_reply_comment_targets_root(self):
        fake_video = AsyncMock()
        fake_video.get_info.return_value = {"aid": 123}
        with patch.object(core, "credential", return_value=object()), patch.object(core.video, "Video", return_value=fake_video), patch.object(core.comment, "send_comment", AsyncMock(return_value={"rpid": 789})) as send:
            result = await core.reply_comment("BV1Mb411e7re", 456, "收到")
        self.assertEqual(result["comment_id"], 789)
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(result["visibility"], "unverified")
        self.assertEqual(send.await_args.kwargs["root"], 456)
        self.assertIsNone(send.await_args.kwargs["parent"])
        with patch.object(core, "credential", return_value=object()), patch.object(core.video, "Video", return_value=fake_video), patch.object(core.comment, "send_comment", AsyncMock(return_value={"rpid": 790})) as send:
            await core.reply_comment("BV1Mb411e7re", 456, "收到", parent_id=457)
        self.assertEqual(send.await_args.kwargs["parent"], 457)
        with self.assertRaises(core.BiliError):
            await core.reply_comment("BV1Mb411e7re", 0, "收到")

    async def test_verify_reply_uses_anonymous_thread_and_distinguishes_not_found(self):
        fake_video = AsyncMock()
        fake_video.get_info.return_value = {"aid": 123}
        thread = AsyncMock()
        thread.get_sub_comments.return_value = {"replies": [{"rpid": 789}]}
        with patch.object(core.video, "Video", return_value=fake_video) as video_ctor, patch.object(core.comment, "Comment", return_value=thread) as comment_ctor:
            result = await core.verify_reply("BV1Mb411e7re", 456, 789)
        self.assertEqual(result["status"], "visible_anonymously")
        self.assertIsNone(video_ctor.call_args.kwargs["credential"])
        self.assertIsNone(comment_ctor.call_args.kwargs["credential"])
        thread.get_sub_comments.return_value = {"replies": []}
        with patch.object(core.video, "Video", return_value=fake_video), patch.object(core.comment, "Comment", return_value=thread):
            result = await core.verify_reply("BV1Mb411e7re", 456, 789)
        self.assertEqual(result["status"], "not_found_in_checked_pages")

    async def test_post_dynamic_plain_text_and_no_secret_in_result(self):
        with self.assertRaises(core.BiliError):
            await core.post_dynamic("hello")
        with patch.object(core, "credential", return_value=object()), patch.object(core.dynamic, "send_dynamic", AsyncMock(return_value={"dyn_id_str": "789", "secret": "do-not-echo"})) as send:
            result = await core.post_dynamic("hello")
        self.assertEqual(result["url"], "https://t.bilibili.com/789")
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(send.await_args.kwargs["info"].contents[0]["raw_text"], "hello")

    async def test_like_skips_already_liked_and_likes_once(self):
        fake = AsyncMock()
        with patch.object(core, "credential", return_value=object()), patch.object(core.video, "Video", return_value=fake):
            fake.has_liked.return_value = True
            self.assertEqual((await core.like_video("BV1Mb411e7re"))["status"], "already_liked")
            fake.like.assert_not_awaited()
            fake.has_liked.return_value = False
            self.assertEqual((await core.like_video("BV1Mb411e7re"))["status"], "liked")
            fake.like.assert_awaited_once_with(status=True)

    async def test_favorite_uses_selected_folder_and_skips_duplicate(self):
        fake = AsyncMock()
        folders = {"list": [{"id": 11, "title": "默认", "fav_state": 0}, {"id": 22, "title": "喜欢", "fav_state": 1}]}
        with patch.object(core, "credential", return_value=object()), patch.object(core.video, "Video", return_value=fake), patch.object(core, "api_get", AsyncMock(return_value=({"mid": 42}, {}))), patch.object(core.favorite_list, "get_video_favorite_list", AsyncMock(return_value=folders)):
            self.assertEqual((await core.favorite_video("BV1Mb411e7re", media_id=22))["status"], "already_favorited")
            fake.set_favorite.assert_not_awaited()
            self.assertEqual((await core.favorite_video("BV1Mb411e7re"))["status"], "favorited")
            fake.set_favorite.assert_awaited_once_with(add_media_ids=[11])
            with self.assertRaises(core.BiliError):
                await core.favorite_video("BV1Mb411e7re", media_id=99)

    async def test_video_gallery_deduplicates_and_filters_cover_host(self):
        bvid = "BV1Mb411e7re"
        fake = AsyncMock()
        fake.get_info.return_value = {"title": "示例", "pic": "https://evil.example/cover.jpg", "owner": {"name": "作者"}, "duration": 90}
        recent = {"items": [{"bvid": bvid}, {"bvid": bvid}]}
        with patch.object(core, "mentions", AsyncMock(return_value=recent)), patch.object(core.video, "Video", return_value=fake):
            result = await core.video_gallery()
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["cover_url"], "")
        fake.get_info.assert_awaited_once()
        self.assertEqual(core.cover_url("http://i1.hdslb.com/bfs/archive/x.jpg?foo=bar"), "https://i1.hdslb.com/bfs/archive/x.jpg")


if __name__ == "__main__":
    unittest.main()
