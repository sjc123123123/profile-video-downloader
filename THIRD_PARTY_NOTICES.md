# 第三方来源与许可（审核稿）

本文件用于保留来源信息，不表示已经确认所有代码可以按单一许可证重新授权。

| 文件/部分 | 来源 | 相关许可/说明 |
|---|---|---|
| `abogus.py` | [TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader)，经 [Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API) 的实现修改 | 文件头注明 GPLv3 来源；GPLv3 全文见 `THIRD_PARTY_LICENSES/GPL-3.0.txt`。发布前需核对具体代码版本和权利人声明。 |
| `xbogus.py` | [Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API) | 文件头注明来源；该项目当前标注 Apache-2.0，全文见 `THIRD_PARTY_LICENSES/Apache-2.0.txt`。需核对引用版本。 |
| `kuaishou_core.py`、`kuaishou_video_detail.graphql` | 参考 [MediaCrawler](https://github.com/NanmiCoder/MediaCrawler) 的签名与查询方式 | NON-COMMERCIAL LEARNING LICENSE 1.1；原文见 `THIRD_PARTY_LICENSES/MediaCrawler-LICENSE.txt`。仅限其许可授权的非商业学习、研究用途，须保留版权与许可声明。 |
| `ffmpeg.exe`、`ffprobe.exe`（如程序包内包含） | [FFmpeg](https://ffmpeg.org/legal.html) | FFmpeg 实际构建的许可证需按发行包核对。审核时确认构建来源、启用的组件和许可证材料。 |
| Python 运行依赖 | 见 `requirements.txt` 与程序包 `_internal` | 各自许可独立适用；发布前核对打包版本与许可文件。 |

## 发布前人工确认

1. 核对上述文件的来源和改动，确认 GPLv3 与快手部分许可适用于拟发布的组合。
2. 保留上游版权、许可文本及必要的修改说明；若发布 EXE，提供构建该 EXE 所用的对应源码。
3. 核对 FFmpeg 构建许可与程序包内第三方依赖的声明。
4. 确认发布说明明确为免费、非商业学习用途，且不鼓励大规模抓取。
