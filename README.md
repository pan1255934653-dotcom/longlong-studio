# 龙龙AI · Longlong AI Studio

面向短片与漫剧制作的本机工作台。把剧本、角色与场景、镜头候选和剪辑交接文件放在同一项目里。首次启动为空白工作区。

A local-first production workspace for short films and animation. Organize scripts, assets, shots and edit handoffs. This public edition starts with an empty local database.

## 在本机运行

建议使用 Python 3.12。安装 FFmpeg，确保终端可以运行 `ffmpeg` 和 `ffprobe`。在项目根目录运行以下命令。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r service/requirements.txt
python service/server.py
```

打开 [本机工作台](http://127.0.0.1:8768)。停止时在终端按 Ctrl+C。端口占用时可加 `--port 8769`。工作台只监听本机，不支持多人共享，不要通过代理或隧道对公网开放。

1. 新建项目，粘贴剧本或导入分镜。可从 [示例表格](cli/examples/shots.csv) 开始。
2. 整理人物、场景、道具和镜头关联。可导入自有素材。
3. 在片段中选用候选，检查时长、声音和顺序。
4. 导出交接包，核对素材清单、字幕和时间线。

如需富文本提示词编辑器，请使用 Node.js 22+，运行 `npm install` 和 `npm run build`，再启动服务。未构建时使用普通文本框。工作台保留第三方模型适配代码。外部生成需要自行配置服务，可能传输所选内容并产生费用。请先用非敏感样例验证。仅安装和运行你信任的插件。

## 离线命令行与测试

```sh
python3 service/longlong.py plan cli/examples/shots.csv --seconds 5
python3 service/longlong.py chapters cli/examples/script.txt
python3 service/longlong.py prose cli/examples/prose.txt
python3 -m unittest discover -s service
```

[命令行说明](cli/README.md) 包含输入格式和预期结果。核心命令只依赖 Python 标准库。

## 数据边界

- 本地数据库、连接凭据、媒体、导出和备份可能包含敏感信息。请保护整个 `data/` 目录及导出的文件。不要上传工作目录、调试日志或原始项目来报告问题。
- 公开版使用重新编写的通用提示词。没有随附既有项目、素材、账号、私有工作流、远程更新或部署环境。未启用本机账号自动发现。部分供应商与剪辑软件集成需要额外依赖和验证。
- 不要在已有工作目录中覆盖安装。请使用新目录，避免混用其他版本的数据。

## 代码来源

早期历史从工作台中筛选剧本与分镜相关变更，保留原作者日期，重写提交说明和身份信息。提交哈希及提交者日期随提取而变化。其他工作台代码作为脱敏快照引入。早期提交可能依赖未随历史迁移的模块，请从 main 最新版开始运行。

The first commits reconstruct selected upstream changes. They preserve author dates, with sanitized metadata. The remaining application was imported as a reviewed snapshot. Use the latest main revision.
