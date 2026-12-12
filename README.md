# ANI-RSS 备用字幕

在 ANI-RSS 的「备用 RSS」表格里，把选中的来源转成「仅字幕」。主源提供视频，备用源提供外挂字幕。支持每条来源独立设置起始集数、集数偏移、简繁、后缀以及暂停和重试。

## 自动更新

暴力猴按自己的自动更新周期直接从 [GitHub Raw](https://raw.githubusercontent.com/paolino16/ani-rss-subtitle-sidecar/main/userscript/ani-rss-subtitles.user.js) 获取新版。已配对的 0.2.1 可以通过原来的本机更新地址过渡到新版。保留脚本名称、命名空间和暴力猴存储里的配对信息。发布界面改动时需递增 `@version`。

Python 后台可在启动后和每小时自动检查本仓库的 `main`。启用方式为在本机创建空文件 `data/auto-update` 并启动服务。检查失败后 15 分钟再试。当前分支不是 main、存在本地代码改动或无法快进时跳过更新。后台代码有变化时先等待当前轮询和提取结束，再自动重启工作进程。只有脚本或说明文件变化时继续运行。更新结果记录在 `data/worker.log`。移除该空文件可以停止后续检查。

## 首次配置

使用 Windows、Python 3.11 或更高版本、Git 和 FFmpeg。确认 `ffmpeg` 和 `ffprobe` 已加入 PATH。ANI-RSS 使用本机 7789 端口，配置位于用户目录的 `ani-rss`，下载工具选 qBittorrent，关闭「自动跳过」。主源文件名需包含季集号和方括号包围的字幕组名。

```powershell
python -m pip install -r requirements.txt
python sidecar.py prepare
New-Item -ItemType File -Path data/auto-update -Force
python sidecar.py serve
```

服务仅监听 127.0.0.1。可将 `pythonw.exe sidecar.py serve` 配置为登录时运行的 Windows 计划任务，任务名为 `ANI-RSS Subtitle Sidecar`，起始目录使用当前仓库。字体索引可通过 `SUBTITLE_FONT_HELPER_CONFIG` 环境变量或 `data/font-helper-path.txt` 指定 SubtitleFontHelper 的 TOML 完整路径。

首次配对请将本机生成的 `ani-rss-subtitles.user.js` 安装到暴力猴，然后打开一次 ANI-RSS 订阅页面。`data/` 包含本机令牌、任务、下载和日志。生成的配对脚本含本机令牌。这些内容由 Git 忽略，只在本机使用。

## 任务处理

- 只选择达到起始集且未被禁止下载的条目。使用当前订阅的匹配规则。标签无法确定简繁时会读台词，仍有歧义就分别保存候选轨道。
- 已有同哈希的普通下载只读取完成文件。后台自己下载的临时视频在字幕安全保存后清理。主视频未到时，字幕留在本机等待。
- 连接失败会显示服务名称并退避重试。已有下载会先查哈希，提取成功的字幕会从保存的位置继续挂载。下载器等待连接时，检查 qBittorrent 当前状态。
- 运行 `python sidecar.py status` 可查看来源状态。
