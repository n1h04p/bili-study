"""Network-free tests for timeline accuracy and read-only pagination."""
from array import array
import io
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import wave

import av
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
import core
import frames
import samples
import server

BV = "BV1Mb411e7re"


def motion_source():
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp4") as mux:
        stream = mux.add_stream("mpeg4", rate=10)
        stream.width, stream.height = 160, 90
        for i in range(30):
            # A moving white square plus a one-frame flash between samples.
            image = Image.new("RGB", (160, 90), "red" if i == 13 else "black")
            ImageDraw.Draw(image).rectangle((5*i, 30, 5*i+8, 40), fill="white")
            for packet in stream.encode(av.VideoFrame.from_image(image)):
                mux.mux(packet)
        for packet in stream.encode():
            mux.mux(packet)
    buf.seek(0)
    return buf


def audio_source():
    # 44.1 kHz stereo AAC. One second silence, one second tone, one second silence.
    buf = io.BytesIO()
    rate = 44100
    with av.open(buf, "w", format="mp4") as mux:
        stream = mux.add_stream("aac", rate=rate)
        stream.layout = "stereo"
        for pos in range(0, 3*rate, 1024):
            n = min(1024, 3*rate-pos)
            raw = array("h")
            for i in range(pos, pos+n):
                y = int(12000 * math.sin(2*math.pi*440*i/rate)) if rate <= i < 2*rate else 0
                raw.extend((y, y))
            frame = av.AudioFrame(format="s16", layout="stereo", samples=n)
            frame.sample_rate, frame.pts = rate, pos
            frame.planes[0].update(raw.tobytes())
            for packet in stream.encode(frame):
                mux.mux(packet)
        for packet in stream.encode():
            mux.mux(packet)
    buf.seek(0)
    return buf


class MediaTests(unittest.TestCase):
    def test_moving_square_and_unsampled_flash(self):
        result = samples.decode_motion(motion_source(), 0.5, 2.5, 4)
        self.assertEqual(result["timestamps"], [0.5, 1.0, 1.5, 2.0])
        self.assertEqual(result["decoded_frames"], 20)
        peak = result["change_peaks"][0]
        self.assertIn(peak["seconds"], (1.3, 1.4))
        self.assertEqual(peak["near_peak_start"], 1.3)
        img = Image.open(io.BytesIO(result["media"])).convert("L")
        self.assertEqual(img.size, (776, 494))
        for i in range(4):
            x = (i%2)*388 + 2 + round((29 + i*25)*2.4)
            self.assertGreater(img.getpixel((x, (i//2)*247 + 86)), 210)

    def test_no_duplicates_at_low_frame_rate(self):
        result = samples.decode_motion(motion_source(), 0.5, 0.8, 24)
        self.assertEqual(result["timestamps"], [0.5, 0.6, 0.7])
        with self.assertRaises(core.BiliError):
            samples.decode_motion(motion_source(), 0, 0.1, 3)

    def test_audio_crop_resample_and_tone(self):
        result = samples.decode_audio(audio_source(), 0.5, 2.5)
        self.assertEqual((result["actual_start"], result["actual_end"]), (0.5, 2.5))
        with wave.open(io.BytesIO(result["media"])) as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getnframes()), (24000, 1, 48000))
            data = array("h", wav.readframes(48000))
        a, b, c, d = result["rms_dbfs_per_half_second"]
        self.assertLess(max(a, d), -50)
        self.assertGreater(min(b, c), -20)
        cycles = sum(data[i] < 0 <= data[i+1] for i in range(12000, 35999))
        self.assertAlmostEqual(cycles, 440, delta=2)

    def test_audio_source_boundary_and_missing_tracks(self):
        url = "https://a.bilivideo.com/a.m4s"
        dash = {"audio": [{"baseUrl": "https://wrong.invalid", "bandwidth": 999},
                          {"base_url": url, "bandwidth": 128}]}
        self.assertEqual(frames.select_stream({"dash": dash}, "audio"), url)
        for payload in ({}, {"dash": dash, "is_drm": True}, {"dash": {"audio": dash["audio"][:1]}}):
            with self.assertRaises(core.BiliError):
                frames.select_stream(payload, "audio")
        with self.assertRaises(core.BiliError):
            samples.decode_audio(motion_source(), 0, 1)
        with self.assertRaises(core.BiliError):
            samples.decode_motion(audio_source(), 0, 1, 4)

    def test_timeout_and_decode_budget(self):
        with self.assertRaises(core.BiliError):
            samples.check_limit(SimpleNamespace(deadline=0), 1)
        with self.assertRaises(core.BiliError):
            samples.check_limit(io.BytesIO(), 2400)


class ReadingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.v = AsyncMock()
        self.v.get_info.return_value = {"aid": 12, "pages": [{"cid": 22, "duration": 5},
                                                            {"cid": 33, "duration": 740}]}
        self.enterContext(patch.object(core.video, "Video", return_value=self.v))
        self.auth = self.enterContext(patch.object(core, "credential", return_value=object()))

    async def test_invalid_inputs_before_network(self):
        for fn, args in [(server.bili_video_audio, {"duration": 21}),
                         (server.bili_video_motion, {"count": 25}),
                         (server.bili_video_motion, {"start": float("nan")})]:
            result = await fn(BV, **args)
            self.assertEqual(len(result), 1)
            self.assertIn("error", result[0].text)
        for kwargs in ({"page": 0}, {"offset": -1}, {"end": 361}, {"limit": 151}, {"end": float("inf")}):
            self.assertIn("error", await server.bili_danmaku(BV, **kwargs))
        for kwargs in ({"root_id": 0}, {"page": 0}, {"order": "random"}, {"limit": 21}, {"offset": 20}):
            self.assertIn("error", await server.bili_comments(BV, **kwargs))
        self.v.get_info.assert_not_called()

    async def test_part_and_truncated_end(self):
        self.v.get_download_url.return_value = {"dash": {"audio": [{"baseUrl": "https://a.bilivideo.cn/a"}]}}
        with patch.object(samples, "extract", return_value={"media": b"test"}) as extract:
            result = await samples.sample(BV, "audio", 738, 5, page=2)
            self.assertEqual(result["end"], 740)
            self.auth.assert_called_once_with(True)
            self.v.get_download_url.assert_awaited_once_with(cid=33)
            self.assertEqual(extract.call_args.args[2:4], (738, 740))
        with self.assertRaises(core.BiliError):
            await samples.sample(BV, "audio", 0, 2, page=3)
        with self.assertRaises(core.BiliError):
            await samples.sample(BV, "audio", 5, 2)

    async def test_danmaku_boundary_sort_paging_and_privacy(self):
        self.v.get_danmakus.return_value = [
            SimpleNamespace(text=str(i), id_=i, dm_time=t, crc32_id="private")
            for i, t in [(4, 361), (3, 360), (2, 360), (1, 359), (0, 358)]]
        args = dict(page=2, start=359, end=361, limit=2)
        a = await core.danmaku(BV, **args)
        self.v.get_danmakus.assert_awaited_once_with(cid=33, from_seg=0, to_seg=1)
        self.assertEqual(a["next_offset"], 2)
        b = await core.danmaku(BV, offset=a["next_offset"], **args)
        self.assertEqual(b["items"], [{"seconds": 360, "text": "3"}])
        self.assertEqual([x["text"] for x in a["items"]], ["1", "2"])
        self.assertIsNone(b["next_offset"])
        self.assertEqual(b["next_start"], 361)
        await core.danmaku(BV, page=2, start=359, end=360)
        self.v.get_danmakus.assert_awaited_with(cid=33, from_seg=0, to_seg=0)
        empty = await core.danmaku(BV, page=2, start=720)
        self.assertEqual((empty["end"], empty["next_start"], empty["items"]), (740, None, []))

    async def test_comment_cursor_and_order(self):
        pages = [{"page": {"num": n, "size": 20, "count": 21},
                  "replies": [{"rpid": i+1} for i in range((n-1)*20, min(n*20, 21))]} for n in (1, 2)]
        with patch.object(core.comment, "get_comments", AsyncMock(side_effect=[pages[0]]*3 + [pages[1]])) as get:
            seen, page, offset = [], 1, 0
            while page is not None:
                batch = await core.comments(BV, limit=7, order="time", page=page, offset=offset)
                seen.extend(r["rpid"] for r in batch["items"])
                page, offset = batch["next_page"], batch["next_offset"]
            self.assertEqual(seen, list(range(1, 22)))
            self.assertEqual(get.call_args.kwargs["order"], core.comment.OrderType.TIME)
            self.assertEqual(get.call_args.kwargs["page_index"], 2)
            self.auth.assert_called_with(True)

    async def test_reply_thread_and_wrong_page(self):
        thread = AsyncMock()
        thread.get_sub_comments.return_value = {"page": {"num": 2, "count": 21},
                                                 "replies": [{"rpid": 33, "parent": 32}]}
        with patch.object(core.comment, "Comment", return_value=thread):
            result = await core.comments(BV, root_id=31, page=2)
            thread.get_sub_comments.assert_awaited_once_with(page_index=2, page_size=20)
            self.assertEqual(result["items"][0]["parent_id"], 32)
            self.assertEqual(result["items"][0]["root_id"], 31)
            self.assertIsNone(result["next_page"])
            with self.assertRaises(core.BiliError):
                await core.comments(BV, root_id=31, page=3)
