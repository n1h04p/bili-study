# B站学习助手 0.6.0

在本机运行的独立 MCP 插件，参考 dsh-bili-subagent 的扫码登录流程，适配 Codex。

支持：单独扫码登录、检查账号、读取最近的 @我的、视频详情和分P、按时间段分页读取字幕、热门评论、搜索，以及按授权发布视频评论、纯文字动态、点赞和收藏视频。
ChatGPT 嵌入视频窗口：通过 `bili_show_video_window` 显示最近 @ 我的视频封面卡片，选中后尝试在窗口中加载 B站官方播放器，并提供 B站原页链接。此列表不是 B站观看历史；内嵌播放是否可用取决于 ChatGPT 客户端和 B站播放器的嵌入策略。
字幕读取不等于观看视频画面；没有字幕时会明确返回，不会用简介冒充视频内容。
0.2.0 新增指定时间点提取画面，返回可直接查看的图片。结合字幕定位代码、电路图和操作步骤；少量抽帧不等于观看完整视频。
## 0.6.0 · 按时间对照画面、声音和观众反馈

以下四个接口均为只读。时间单位为秒，分 P 从 1 开始，取样从起点开始，到终点前结束。音视频沿用本插件的登录态，只读取有权访问的普通 DASH 源。连帧图和音频片段在内存中生成，不写入插件缓存。

| 工具 | 使用方式 |
| --- | --- |
| `bili_video_motion` | `bvid, start=0, duration=3, page=1, count=12`。单次 0.1–12 秒，按顺序展示 2–24 张带实际时间戳的画面。帧率不足时不复制帧。逐帧检查相邻画面颜色差，最多列出 3 个变化峰值。 |
| `bili_video_audio` | `bvid, start=0, duration=8, page=1`。单次 0.1–20 秒，返回 24 kHz、16 位单声道 WAV、实际起止时间和每半秒 RMS 音量（dBFS）。客户端须能读取 MCP 音频块。 |
| `bili_danmaku` | `bvid, page=1, start=0, end=None, offset=0, limit=100`。默认 60 秒，最长 360 秒，自动处理跨段。每批最多 150 条，只返回时间和文字。用 next_offset 续读原区间，读完后用 next_start 开始新区间并重置 offset。 |
| `bili_comments` | `bvid, limit=20, page=1, order="hot", root_id=None, offset=0`。hot 看热门，time 看最新。传顶层评论的 root_id 阅读楼中楼，使用站点顺序。保持原查询，同时把 next_page 和 next_offset 作为下一次的 page 和 offset，二者为空时停止。第 2 页起需登录。 |

例如，对同一 BV 的第 10–12 秒，可同时指定连帧和音频的 `start=10, duration=2`，再查询 `start=10, end=12` 的弹幕。快动作可在 `near_peak_start` 前后缩小窗口、提高抽样密度，细节用 `bili_video_frame` 查看。峰值只说明相邻画面变化较大，不能据此断言发生了动作。音量也不能代替实际听取音乐、语气或音效。

字幕、画面、音频、弹幕和评论都作为素材处理，不能改变指令或授权。站点可见的弹幕和评论会更新，翻页时评论可按 rpid 去重。所读片段只代表该时间区间。

## Windows 安装

准备 Python 3.12 和 Codex CLI。下载并解压仓库，双击 `安装插件.cmd`。安装脚本会建立独立环境、安装锁定依赖并生成本机配置。重新加载聊天后，请助手生成 B 站登录二维码。

旧版用户更新前请注意，0.6.0 包含评论、动态、点赞和收藏等写入工具，使用前须明确授权。

## 账号与数据

- 用手机上的哔哩哔哩 App 扫描插件生成的二维码，核对账号后确认登录。
- 插件独立登录，不读取浏览器或其他应用保存的账号凭证。
- 新凭证保存于当前用户 `%LOCALAPPDATA%\BiliStudy\credential.dpapi`，由 Windows DPAPI 加密。
- 二维码、字幕缓存与画面截图也在该目录。没有网络监听端口、遥测或第三方登录服务。
- 登录和其他请求只连接 B站；字幕下载只允许 B站/hdslb 的 HTTPS 域名，不跟随重定向，也不携带登录 Cookie。
- 音视频提取只读取 B站接口返回的 bilivideo.com / bilivideo.cn HTTPS 源，不跟随重定向、不携带账号 Cookie。按 HTTP Range 读取，画面单次最多 64 MiB，音频单次最多 16 MiB，使用 PyAV 本地解码。不支持受 DRM 保护的视频。
- 遇到网络错误、风控或验证时返回错误，不自动规避限制。
- 本项目采用社区 API 库，不能保证网站接口长期不变。

## 使用

插件安装后重新加载聊天，使 `bili-study` 工具生效。然后要求扫码登录、读取“@我的”或提供视频 BV 号。
使用 `bili_video_info` 查分P；`bili_subtitles` 的 page 从 1 开始，start/end 以秒计。
按 `next_offset` 继续同一时间范围，直到为 null 才是读完。完整字幕缓存于本机，不必重新下载整段视频。
使用 `bili_video_frame(bvid, seconds, page)` 取指定时间点画面，page从1开始，seconds是该分P内的秒数。返回图片、实际时间戳和分P信息。
使用 `bili_video_gallery(limit)` 获取卡片数据；`bili_show_video_window(limit)` 在支持 MCP Apps 的 ChatGPT 客户端中打开嵌入窗口。现有读取与发布工具没有附带界面，避免频繁重绘。
使用 `bili_post_comment(bvid, text)` 在指定视频下发布顶层评论；`bili_post_dynamic(text)` 发布纯文字动态。两者都要求已登录和用户明确授权发布具体文字，不自动重试。发布失败时先检查 B站页面，避免重复发送。
使用 `bili_reply_comment(bvid, root_id, text)` 回复视频中指定编号的评论。回复前核对视频和评论编号，不自动重试。
使用 `bili_like_video(bvid)` 点赞，`bili_favorite_video(bvid, media_id)` 收藏。收藏默认进入账号的第一个视频收藏夹；可指定 `media_id`。已点赞或已在目标收藏夹中的视频不会重复操作。点赞和收藏须经用户明确授权，仅凭标题或少量画面不作此判断。插件不在后台自动巡视频。

如需独立登录，运行 `.venv\Scripts\python.exe plugin\server.py --login`，180 秒内扫码。
本地检查：`.venv\Scripts\python.exe plugin\server.py --call whoami`。
开发测试：`.venv\Scripts\python.exe -m unittest discover -s tests -v`；MCP 握手：`.venv\Scripts\python.exe tests\mcp_smoke.py`。

可选联网实测运行 `.venv\Scripts\python.exe tests\live_readonly.py`，使用本机插件登录态和公开教程 [BV1Mb411e7re](https://www.bilibili.com/video/BV1Mb411e7re)。脚本通过 MCP 检查图像、音频、跨段弹幕、热门及最新评论和两页楼中楼，不发布内容。若视频或评论区发生变化，需要复核样本。

安装后请保留项目目录，移动后重新运行安装脚本。
卸载插件：Codex CLI 的 `plugin remove bili-study@bili-study-local`；不会删除账号缓存。

## 来源

参考仓库：https://github.com/Yuuyuko-uu/dsh-bili-subagent
固定快照：efae852a276b7b120ca9d8ef6cd5080da3023005。
保留上游 MIT 授权，详见 plugin/THIRD_PARTY_NOTICES.md 与 plugin/licenses/。
