import sys
"""Real MCP stdio handshake and tool boundary test; does not access the network."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        params = StdioServerParameters(command=sys.executable, args=[str(root / "plugin/server.py")], env={**os.environ, "BILI_STUDY_DATA": tmp, "PYTHONUTF8": "1"})
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as s:
                await s.initialize()
                listed = await s.list_tools()
                names = {t.name for t in listed.tools}
                new = {"bili_video_motion", "bili_video_audio", "bili_danmaku", "bili_comments"}
                assert names == new | {"bili_login_start", "bili_login_poll", "bili_whoami", "bili_mentions", "bili_video_info", "bili_video_gallery", "bili_show_video_window", "bili_subtitles", "bili_post_comment", "bili_reply_comment", "bili_verify_reply", "bili_post_dynamic", "bili_like_video", "bili_favorite_video", "bili_search", "bili_video_frame"}, names
                for t in listed.tools:
                    if t.name in new:
                        assert t.annotations.readOnlyHint
                        invalid = await s.call_tool(t.name, {"bvid": "invalid"})
                        assert "error" in json.loads(invalid.content[0].text)
                widget_tool = next(t for t in listed.tools if t.name == "bili_show_video_window")
                assert widget_tool.meta["ui"]["resourceUri"] == "ui://bili-study/video-window-v1.html"
                resources = await s.list_resources()
                widget = next(r for r in resources.resources if str(r.uri) == "ui://bili-study/video-window-v1.html")
                assert widget.mimeType == "text/html;profile=mcp-app"
                read = await s.read_resource(widget.uri)
                assert "player.bilibili.com" in read.contents[0].text
                assert "https://player.bilibili.com" in read.contents[0].meta["ui"]["csp"]["frameDomains"]
                for t in listed.tools:
                    assert t.annotations.destructiveHint is False
                result = await s.call_tool("bili_whoami", {})
                assert not result.isError
                payload = result.structuredContent or json.loads(result.content[0].text)
                assert payload == {"logged_in": False}, result
                blocked = await s.call_tool("bili_mentions", {})
                payload = blocked.structuredContent or json.loads(blocked.content[0].text)
                assert "error" in payload
                print(f"MCP handshake passed; {len(names)} tools; video widget resource present; login gate passed.")


asyncio.run(main())
