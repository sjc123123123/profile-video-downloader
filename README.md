# 抖音、快手主页视频下载

使用 Python 运行 `app.py`。界面支持抖音、快手和 TikTok 主页，一行一个主页链接；也可在“单视频链接”输入框每行输入一个视频链接，检测合格后直接下载到所选目录。TikTok 使用 yt-dlp，公开视频通常无需 Cookie；若需登录，可在界面填写 TikTok Cookie。TikTok 档位缺少帧率时先允许下载，保存前用 FFprobe/FFmpeg 验证实际帧率和完整解码。抖音单视频详情接口返回空数据时，会尝试移动端 Feed 接口。只使用界面填写或从本地文件读取的 Cookie。按所选筛选条件逐个主页下载，每个主页以链接中的唯一标识建立子目录。默认每个主页 100 条；抖音“优先下载原画”默认关闭。第二个标签页可批量转换视频码率。

依赖见 `requirements.txt`，本机还需要 FFmpeg/FFprobe；快手主页签名需要可用的 Edge、Chrome 或 Playwright Chromium。下载结果和错误见界面日志及各主页目录下的 `下载记录.csv`。

## 获取与运行

源码包安装 `requirements.txt` 中的依赖后运行 `python app.py`。Windows 程序包必须保留 EXE 与 `_internal` 文件夹的相对位置。Cookie 只在当前界面中使用，不写入仓库或报告；不要将自己的 Cookie 文件上传到 GitHub。

## 上游来源与许可

详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 `THIRD_PARTY_LICENSES/`。本仓库包含改写和参考的第三方实现。当前为供非商业学习版本。


