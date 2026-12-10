# wechat-video-offline
这是一个用来将微信聊天记录截图转换成消息一条一条弹出来的视频制作程序,离线使用下载到本地使用
# 微信聊天记录逐条弹出视频生成器

纯本地运行的微信聊天截图转视频工具，自动识别气泡边界与收发方向，生成音画同步的 1080p 视频。**所有图片仅在本机处理，绝不上传任何服务器。**

## 核心特性
- 自动兼容微信**深色模式**与**浅色模式**截图
- 自动区分左侧（收到）与右侧（发出）消息，支持点击气泡框手动纠错
- 内置双提示音，支持上传自定义收到/发出音效
- 支持按目标总时长自动计算节奏，零漂移导出 MP4

## 快速使用（无需安装环境）
1. 点击本页右上角绿色 **`<> Code`** 按钮 $\rightarrow$ **`Download ZIP`** 下载并解压。
2. **Windows 用户**：直接双击 **`start_windows.bat`**，会自动打开浏览器进入工具（使用期间请勿关闭弹出的黑色窗口）。
3. **macOS / Linux 用户**：在解压目录打开终端运行 `bash start_mac_linux.sh`。
4. 推荐使用最新版 Chrome 或 Edge 浏览器，以获得最快的本地 MP4 导出速度。

> 注：仓库内 `cli/make_chat_video.py` 为 Python + FFmpeg 命令行版本，适合有几十页超长记录的批量自动化生成，使用时将所有聊天记录截图放在image文件夹中
> 再执行python3 make_chat_video.py --preview后再执行python3 make_chat_video.py --out wechat_video.mp4。
