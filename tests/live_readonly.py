"""Opt-in read-only integration test. No message, account or comment text in logs."""
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import sys
import wave

from PIL import Image
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

VIDEO = "BV1Mb411e7re"
ROOT = Path(__file__).resolve().parents[1]


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "plugin/server.py")],
                                   env={**os.environ, "PYTHONUTF8": "1"})
    failures = []
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()

            async def read(name, **args):
                reply = await session.call_tool(name, {"bvid": VIDEO, **args})
                assert not reply.isError, name
                meta = json.loads(reply.content[0].text)
                if "error" in meta:
                    print(name, meta["error"], meta.get("code"), flush=True)
                    raise AssertionError(name)
                assert meta["bvid"] == VIDEO
                return meta, reply.content[1:]

            async def motion():
                meta, blocks = await read("bili_video_motion", start=1, duration=3, count=9)
                assert blocks[0].mimeType == "image/jpeg"
                img = Image.open(io.BytesIO(base64.b64decode(blocks[0].data)))
                img.load()
                ts = meta["timestamps"]
                assert len(ts) == 9 and ts == sorted(set(ts)) and 1 <= ts[0] <= ts[-1] < 4
                print("motion", img.size, ts, meta["decoded_frames"], meta["change_peaks"])

            async def audio():
                meta, blocks = await read("bili_video_audio", start=15, duration=5)
                assert blocks[0].mimeType == "audio/wav"
                with wave.open(io.BytesIO(base64.b64decode(blocks[0].data))) as wav:
                    assert wav.getframerate() == 24000 and wav.getnchannels() == 1
                    assert abs(wav.getnframes() - 120000) < 5
                assert abs(meta["actual_start"] - 15) < 0.001
                assert max(meta["rms_dbfs_per_half_second"]) > -80
                print("audio", meta["actual_start"], meta["actual_end"], meta["rms_dbfs_per_half_second"])

            async def danmaku():
                first, _ = await read("bili_danmaku", start=350, end=368, limit=10)
                assert first["next_offset"] == 10
                second, _ = await read("bili_danmaku", start=350, end=368, limit=150, offset=10)
                rows = first["items"] + second["items"]
                ts = [row["seconds"] for row in rows]
                assert len(rows) > 10 and ts == sorted(ts) and 350 <= ts[0] < 360 <= ts[-1] < 368
                assert all(set(r) == {"text", "seconds"} and r["text"] for r in rows)
                print("danmaku", first["window_count"], len(rows), ts[0], ts[-1])

            async def comments():
                first, _ = await read("bili_comments")
                assert first["next_page"] == 2 and first["next_offset"] == 0
                second, _ = await read("bili_comments", page=2)
                latest, _ = await read("bili_comments", order="time")
                assert second["items"] and latest["items"]
                assert all(r["content"] is not None for r in first["items"])
                assert {r["rpid"] for r in second["items"]} - {r["rpid"] for r in first["items"]}
                assert latest["items"][0]["rpid"] != first["items"][0]["rpid"]
                print("comments hot1/hot2/time", len(first["items"]), len(second["items"]), len(latest["items"]))
                root = max(first["items"], key=lambda r: r["reply_count"])["root_id"]
                thread, _ = await read("bili_comments", root_id=root)
                assert thread["items"] and all(r["root_id"] == root for r in thread["items"])
                more, _ = await read("bili_comments", root_id=root, page=2)
                assert more["items"] and all(r["root_id"] == root for r in more["items"])
                assert {r["rpid"] for r in more["items"]} - {r["rpid"] for r in thread["items"]}
                print("thread pages 1/2", len(thread["items"]), len(more["items"]))

            for case in (motion, audio, danmaku, comments):
                try:
                    await case()
                    print(case.__name__, "PASS", flush=True)
                except Exception as exc:
                    failures.append(case.__name__)
                    print(case.__name__, "FAIL", type(exc).__name__, flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
