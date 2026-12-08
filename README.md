# 一脉相传

用 AI 眼镜把实验操作自动变成带视频时间轴的 SOP。

戴上 Rokid Glasses 一边做实验一边讲解，录制结束视频自动上传；服务端转写语音、还原操作步骤、提取避坑提醒，生成一份带视频时间轴的实验记录，在网页端查看、编辑和归档。

> TRAE AI 全国大学生创造力大赛 · AI 硬件赛道参赛作品

## 解决什么问题

生物医学实验室里，很多操作细节只存在于师兄师姐的脑子里。新人跟着做一遍，笔记记不全；过两周自己复盘，也想不起当时为什么那么做。

一脉相传把「手上的操作 + 嘴上的讲解」一起录下来，自动整理成材料清单、操作步骤、避坑提醒，每条步骤都能点回原始画面。

## 功能

**眼镜端**

- 触摸板一键开始 / 结束录制，单次最长 10 分钟
- 1080p30 第一视角视频 + 音频
- 录制中只在右上角显示极简计时，不遮挡视野
- 录完自动按 4MB 分片上传，显示进度与任务编号

**服务端**

- 任务状态机：`uploading → uploaded → transcribing → structuring → done / failed`
- ffmpeg 抽取音轨 → 混元 ASR 异步转写，解析 SRT 毫秒时间戳
- hy3 结构化：标题、材料、操作步骤、避坑清单、异常现象
- 按步骤时间点抽帧，缩略图嵌入对应步骤
- SSE 实时推送进度，支持 Markdown 导出

**网页端**

- 任务列表 + 视频播放器 + 时间轴跳转
- 标题、材料、步骤、避坑在线编辑
- 步骤和避坑支持增删，任务可重命名、删除
- 可直接上传视频继续整理；白天 / 黑夜模式

## 目录结构

```
glasses/   Rokid Glasses 端 Android App（Kotlin + Compose + CameraX）
server/    FastAPI 服务端（SQLite + ffmpeg + 混元 ASR + hy3）
web/       单文件网页端（原生 HTML / CSS / JS）
```

## 技术栈

| 部分 | 技术 |
|---|---|
| 眼镜端 | Kotlin 2.0、Jetpack Compose、CameraX 1.3、Android 12（API 31） |
| 服务端 | FastAPI、SQLite、ffmpeg、requests |
| 转写 | 腾讯混元 ASR（异步任务，SRT 字幕时间戳） |
| 结构化 | hy3（OpenAI 兼容接口） |
| 网页端 | 单文件 HTML + 原生 JS |
| 构建 | GitHub Actions 自动编译 APK |

## 快速开始

### 服务端

需要系统安装 `ffmpeg`。

```bash
cd server
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

配置环境变量（也可以写进 `server/.env`）：

```bash
export LABLENS_ASR_PROVIDER=hy
export HY_ASR_BASE_URL=https://your-asr-endpoint
export HY_ASR_API_KEY=你的密钥
export HY_ASR_MODEL=hy-asr-3.0-preview
# 供 ASR 回源拉取音频的公网地址
export LABLENS_PUBLIC_BASE=http://你的服务器:8080

export LABLENS_LLM_BASE_URL=https://your-llm-endpoint/v1
export LABLENS_LLM_API_KEY=你的密钥
export LABLENS_LLM_MODEL=hy3
```

启动：

```bash
venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8101
```

### 网页端

服务端会自动托管 `web/` 目录，直接访问服务端地址即可。开发时也可以单独用任意静态服务器打开 `web/index.html`。

### 眼镜端

在 Android 12（API 31）设备上构建。默认服务端地址是 `http://127.0.0.1:8080`，构建自己的 APK 时用参数覆盖：

```bash
cd glasses
gradle assembleDebug -PserverBaseUrl=http://你的服务器:8080
```

产物在 `glasses/app/build/outputs/apk/debug/app-debug.apk`。

## 部署

```bash
bash server/deploy.sh
```

脚本会同步代码、创建虚拟环境、注册 systemd 服务（默认监听 `127.0.0.1:8101`）。之后用 nginx 把对外端口反代到 `127.0.0.1:8101`，具体配置见 `server/deploy.sh` 末尾注释。

注意：`LABLENS_PUBLIC_BASE` 必须是对外可访问的地址，混元 ASR 需要按这个地址回源拉取音频。

## 已知限制

- 混元 ASR 只接受公网可访问的音频 URL，本地调试需要内网穿透或公网服务器
- 删除或新增步骤会重新渲染详情页，视频回到开头
- 眼镜端为单次录制，不支持断点续录

## 说明

本项目为赛事期间从 0 到 1 完成的作品，代码中的服务器地址、密钥均已移除，运行前请填入自己的配置。
