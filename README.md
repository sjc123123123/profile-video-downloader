# 主页视频下载（发布审核稿）

使用 Python 运行 `app.py`。界面支持抖音和快手主页，一行一个主页链接；只使用界面填写或从本地文件读取的 Cookie。按所选筛选条件逐个主页下载，每个主页以链接中的唯一标识建立子目录。默认每个主页 100 条；抖音“优先下载原画”默认关闭。第二个标签页可批量转换视频码率。

依赖见 `requirements.txt`，本机还需要 FFmpeg/FFprobe；快手主页签名需要可用的 Edge、Chrome 或 Playwright Chromium。下载结果和错误见界面日志及各主页目录下的 `下载记录.csv`。

## 获取与运行

源码包安装 `requirements.txt` 中的依赖后运行 `python app.py`。Windows 程序包必须保留 EXE 与 `_internal` 文件夹的相对位置。Cookie 只在当前界面中使用，不写入仓库或报告；不要将自己的 Cookie 文件上传到 GitHub。

## 上游来源与许可

详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 `THIRD_PARTY_LICENSES/`。本仓库包含改写和参考的第三方实现，发布时须保留相应声明。当前为供审核的非商业学习版本，尚未确定统一项目许可证；不要在审核前给整个仓库添加 MIT/Apache 等统一许可。

## 发布前许可检查

`abogus.py` 注释注明源于 GPLv3 项目 TikTokDownloader；`xbogus.py` 标注 Evil0ctal 项目来源。`kuaishou_core.py` 与 GraphQL 查询参考 MediaCrawler，其许可为 NON-COMMERCIAL LEARNING LICENSE 1.1。公开发布前须核对这些代码的实际来源、许可兼容性与归属。本目录没有数据库凭据或数据库模块。
