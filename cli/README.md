# 龙龙AI · Longlong AI Core

把中文分镜表编排为受时长限制的生成片段。支持中英文剧本章节、带秒数的分镜文本和 CSV。全程本地运行，无需 API 密钥。Python 3.10+，仅使用标准库。

Local screenplay and storyboard tools for video production. Parse chapters, read camera directions, and group adjacent shots within a time budget. This edition contains no model clients or hosted services.

## 快速试用

在 cli 目录运行以下命令。

```sh
python3 ../service/longlong.py plan examples/shots.csv --seconds 5
python3 ../service/longlong.py chapters examples/script.txt
python3 ../service/longlong.py prose examples/prose.txt
python3 -m unittest discover -s ../service
```

示例把 3 秒、2 秒和 4 秒的三个镜头编成两段。第一段在桌面拍摄，第二段切到窗边。输出 JSON 中，`segmentCount` 为 2，`plannedDuration` 为 9，`durationDelta` 为 0。

| 输入 | 规则 |
| --- | --- |
| CSV | 使用 UTF-8，包含画面和时长列。时长以秒为单位，可增加镜头、场景、台词等列。 |
| 剧本文本 | 使用独立行标记章节，如「第一集」「第二章」或「EP 1」。 |
| 分镜文本 | 先写「【标题｜5秒】」，再逐行写「【近景，约5秒：动作】」。 |

编排会保留镜头顺序，遇到明确的场景变化时分段。单个镜头超过上限时会提示修改，避免截断动作。程序不会生成视频或调用外部模型。

## 数据与提交

输出可能保留原文、备注和额外列。请在本地处理未公开剧本，把输入和输出放到仓库外。提交问题时只使用虚构的最小示例。

## 版本来源

这是从龙龙AI工作台提取的独立模块。早期记录仅保留相关源码变更及原作者日期，提交说明与署名经过整理，提交哈希已变化。部分历史版本依赖工作台中的其他模块。请使用 main 最新版本独立运行。示例、命令行入口和独立测试在提取时加入。

The history is a filtered reconstruction of upstream code changes. Author dates are preserved. Committer dates reflect the extraction. Earlier revisions may depend on omitted components. Use the latest main revision for standalone operation.
