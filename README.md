# ANI-RSS 备用字幕

在 ANI-RSS 的「备用 RSS」表格里，把选中的来源转成「仅字幕」。主源提供视频，备用源提供外挂字幕。支持每条来源独立设置起始集数、集数偏移、简繁、后缀以及暂停和重试。

## 在已经配置好的电脑上更新

1. 双击 `update.cmd`。它会在当前目录执行 `git pull --ff-only`、检查 Python 文件并生成本机配对脚本。已运行的「ANI-RSS Subtitle Sidecar」计划任务会重启。正在提取时，等这次完成再运行更新。
2. 第一次从旧版升级时，用本机生成的 `ani-rss-subtitles.user.js` 替换暴力猴里的同名脚本，保存并打开一次 ANI-RSS 订阅页，让暴力猴保存配对信息。使用脚本管理器里的名称和命名空间来保持同一份脚本。
3. 此后，在暴力猴里点「检查更新」，再刷新订阅页。更新地址指向本机的 `http://127.0.0.1:17790/ani-rss-subtitles.user.js`，由后台提供不含配对令牌的脚本。更新界面前需递增脚本的 `@version`。

## 首次配置

使用 Windows、Python 3.11 或更高版本、Git 和 FFmpeg。确认 `ffmpeg` 和 `ffprobe` 已加入 PATH。ANI-RSS 使用本机 7789 端口，配置位于用户目录的 `ani-rss`，下载工具选 qBittorrent，关闭「自动跳过」。主源文件名需包含季集号和方括号包围的字幕组名。

```powershell
python -m pip install -r requirements.txt
python sidecar.py prepare
python sidecar.py serve
```

服务仅监听 127.0.0.1。可将 `pythonw.exe sidecar.py serve` 配置为登录时运行的 Windows 计划任务，任务名为 `ANI-RSS Subtitle Sidecar`，起始目录使用当前仓库。字体索引可通过 `SUBTITLE_FONT_HELPER_CONFIG` 环境变量或 `data/font-helper-path.txt` 指定 SubtitleFontHelper 的 TOML 完整路径。

`data/` 包含本机令牌、任务、下载和日志。生成的配对脚本含本机令牌。这些内容由 Git 忽略，只在本机使用。

## 任务处理

- 只选择达到起始集且未被禁止下载的条目。使用当前订阅的匹配规则。标签无法确定简繁时会读台词，仍有歧义就分别保存候选轨道。
- 已有同哈希的普通下载只读取完成文件。后台自己下载的临时视频在字幕安全保存后清理。主视频未到时，字幕留在本机等待。
- 连接失败会显示服务名称并退避重试。已有下载会先查哈希，提取成功的字幕会从保存的位置继续挂载。下载器等待连接时，检查 qBittorrent 当前状态。
- 运行 `python sidecar.py status` 可查看来源状态。
