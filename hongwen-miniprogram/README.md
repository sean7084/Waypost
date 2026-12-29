# 泓问小程序（原生）

泓问是 Waypost 的客户自助排障助手。本目录是它的**微信原生小程序**客户端：
WXML / WXSS / JS / JSON 四件套，无 uni-app、无 Vue、无构建步骤——微信开发者工具
直接打开本目录即可运行。

- AppID：`wxd152caad9f9c76ef`（独立于巡检小程序）
- 后端：Waypost Django，客户 API 命名空间 `/api/v1/hongwen`
- 品牌：所有界面文案均为「泓问」

## 目录结构

```
app.js / app.json / app.wxss     全局入口、页面注册、token 化全局样式
config/env.js                    手翻 ENV（dev / prod）与 API_BASE / API_ORIGIN
styles/tokens.wxss               由 static/design/tokens.json 生成，勿手改
pages/index/                     首页：内部范围说明 + 功能介绍 + 示例问答，登录自愿
pages/index/samples.js           首页静态文案与示例对话（无 wx/网络依赖）
pages/chat/                      bootstrap、会话抽屉、流式渲染、语音/TTS
components/input-bar/            文本、图片（压缩）、录音
components/message-list/         mixed 展开、语音播放、附件预览、消息操作
utils/request.js                 Bearer + 401 刷新一次重试 + uploadFile/downloadFile
utils/sse.js                     enableChunked + onChunkReceived 的 SSE 传输与分帧
utils/utf8.js                    手写 UTF-8 解码（原生微信无 TextDecoder）
utils/api.js                     端点封装与 start/delta/final/done/error 生命周期
utils/audio.js                   TTS 下载、本地持久化、可播放 URL
utils/image.js                   chooseMedia → compressImage → saveFile
utils/auth.js                    会话存储（不再保存昵称/头像）
utils/header-metrics.js          自定义导航栏高度与状态栏内缩
scripts/ci.js                    miniprogram-ci preview / upload
static/icons/                    消息操作图标
```

## 开发

```bash
npm ci
npm run lint
npm test
```

微信开发者工具 → 导入项目 → 选择本目录（`miniprogramRoot` 为 `./`）。
本地联调时勾选「不校验合法域名」，`config/env.js` 的 `ENV` 保持 `'dev'`，
指向 `http://127.0.0.1:8000/api/v1/hongwen`。

发布前**手工**把 `config/env.js` 的 `ENV` 翻成 `'prod'`
（`https://waypost.istore-tech.cn/api/v1/hongwen`），并确认该域名已加入
微信公众平台「开发管理 → 开发设置 → 服务器域名」的 request / uploadFile /
downloadFile **三个**白名单。仓库里始终保持 `'dev'`，避免新克隆误连生产。

DevTools 自动化 harness 用 storage 键 `HARNESS_API_BASE` 把客户端指向它自起的
:8001 服务：`config/env.js` 的三个导出是 dev-only getter，读到该键就整体切换。
不能用 `evaluate` 改 `require('config/env')`——DevTools 用全局 `Function` 构造
evaluate 函数体，那里的 require 与 `utils/request.js` 拿到的不是同一个模块实例，
改了也不生效（历史上因此误以为用例在打 :8001，实际一直在打本机 :8000）。
`ENV` 翻到 `'prod'` 后该钩子失效，发布包不受影响。

## 设计 token

`styles/tokens.wxss` 由仓库根的设计 token 生成器统一产出，与 Web 端和巡检小程序
共用同一份 `static/design/tokens.json`：

```bash
python ../scripts/build_design_tokens.py          # 重新生成
python ../scripts/build_design_tokens.py --check  # 校验漂移
```

所有 WXSS 只允许使用 `var(--wp-*)`，不得写死色值。

## 真机预览 / 上传

```bash
npm run preview    # 生成 preview-qr.jpg，用微信扫码真机体验
npm run upload     # 推送开发版本到公众平台（版本管理 → 开发版本）
node scripts/ci.js preview --dry-run   # 只校验 appid + 私钥配置
```

**版本规则**：泓问小程序有自己的 **1.0.x 版本线**，与后端 `v0.x.y` 发布 tag 无关。
版本唯一来源是 `package.json` 的 `version`，**上传前先递增**；任何通道都不许手填
后端 tag 当版本号（曾把体验版传成 `0.10.0`，低于线上 1.0.4，无法提审）。

**强制更新**：客户端启动时双保险——
1. `wx.getUpdateManager()`（`app.js`）在后台检测/下载新包，下载完成后弹不可取消的
   重启提示；下载失败提示删除小程序后重新搜索打开。
2. 后端版本门控：`app.js` 冷启动请求匿名接口 `GET /api/v1/hongwen/client-config`
   （`{min_version, force_update, latest_version}`），若 `force_update` 为真且
   `config/env.js` 的 `VERSION` < `min_version`，置 `globalData.versionBlocked` 并弹
   不可取消的「版本过低」弹窗；`pages/index`、`pages/chat` 的 `onShow` 会重新弹窗并
   跳过业务加载。`config/env.js` 的 `VERSION` 必须与 `package.json` 的 `version`
   一致（`utils/version.test.js` 守护）。
   发布新 MP 后由运维执行
   `manage.py set_mp_client_config --client hongwen --min-version X --latest-version X --force-update`
   （见 `docs/OPERATIONS_RUNBOOK.md` §11c）。

`scripts/ci.js`（miniprogram-ci，主通道）从仓库根 `.env` 读取：

| 变量 | 说明 |
| --- | --- |
| `WECHAT_HONGWEN_CI_PRIVATE_KEY` | `private.wxd152caad9f9c76ef.key` 的路径，或私钥内容本身 |
| `WECHAT_HONGWEN_APPID` | 可选，默认取 `project.config.json` 的 appid |

私钥在公众平台「开发管理 → 开发设置 → 小程序代码上传」下载，**不要提交**。
若报 errCode `-10008`（invalid ip），说明本 appid 开启了代码上传 IP 白名单而本机
出口 IP 不在其中。此时改用**开发者工具 HTTP 服务端口**的备用通道——它用工具已登录
的微信号，不受 CI 白名单限制：

```bash
npm run devtools:upload    # node scripts/devtools.js upload
npm run devtools:preview   # 生成 preview-qr.jpg
node scripts/devtools.js upload --desc "视频直发" --dry-run   # 只校验端口/登录/版本
```

`scripts/devtools.js` 自动从 `%LOCALAPPDATA%\微信开发者工具\User Data\<MD5>\Default\.ide`
发现服务端口，先 `GET /v2/islogin` 确认工具已登录，再调 `/v2/upload`。版本号同样只读
`package.json`——**没有 `--version` 参数**，杜绝再次填错。

提审顺序（每次都要遵守）：先上传代码 → 再在后台「用户隐私保护指引」里按新包重新
保存（后台按已上传版本识别接口调用，未上传时保存会返回不带原因的 `ret:10000`）→
再提交审核。当前包只采集手机号（`getPhoneNumber`），不再采集昵称/头像。

## 必须在开发者工具 / 真机手测的项目

终端里的 lint 与 vitest 只覆盖纯逻辑（UTF-8、SSE 分帧、401 刷新）。以下依赖
微信运行时，**无法在 CI 中自动验证**，每次改动后请手测：

1. 首页先浏览后登录：全新用户进入首页**不自动跳转**，可直接看功能介绍与示例问答；
   唯一可见登录入口是「手机号登录」按钮，用原生 `open-type="getPhoneNumber"`
   （先静默 `wx.login` 拿 openid 会话，再换手机号并附加到账号；**微信登录按钮已移除**）。
   无强制弹窗；**拒绝手机号授权不建会话**、留在首页并提示重新点击「手机号登录」。
   同时确认首屏显著显示「仅限内部员工可使用」。
2. 聊天页不再请求头像/昵称授权（`wx.getUserProfile` 已移除）；聊天页顶部**没有**常驻 AI 横幅，
   仅逐条回复带「AI生成」标签；首页示例问答上方保留 AI 提示条（`home-ai-notice`）。
   以上状态由 `pages/chat/chat-notice.test.js` 守护，已在 CI 的
   `Lint and test the Hongwen mini program` 任务里执行。
3. 手机号授权改为会话抽屉内的「授权手机号（可选）」：聊天页顶部不再有横幅，
   原生弹窗的允许/拒绝两条路径都要验（拒绝后不影响使用，`has_phone` 不变）。
4. 会话抽屉：新建、切换、重命名（可编辑弹窗）、删除当前会话后自动 bootstrap。
5. 流式回复：打字机逐字出现、`quick_replies` 排障按钮可点、附件图片可预览。
6. 语音录制：电平条随音量起伏、取消/发送两条路径、转写文本回填、自动朗读回复；
   发出后的语音气泡**可点击播放且同时显示转写文字**（本地即时气泡与重进会话后的历史气泡都要验）。
7. TTS 播放：`speak/stream` 直连与 `speak` 下载回退两条路径、再次点击停止。
8. 重答（regenerate）：仅最新回复可用，失败时回滚原文。
9. 照片/视频上传：`+` 菜单只有两个入口「拍照/拍摄视频」「从相册选择照片/视频」；选完点完成后
   「已附加」横条与提示**立即出现**（不等压缩/上传）；图片压缩后 ≤15MB，附加后随文字/语音一起提交
   （视频可无文字直接发送）；语音+附件发送后附件横条随回合结束即清除。
10. access 过期（2h）后自动用 refresh 换新并重试；refresh 失效时清态回到登录页。
11. 自定义导航栏在刘海屏/胶囊按钮下不遮挡标题，抽屉顶部对齐。

## 相关文档

- [设计系统](../docs/DESIGN_SYSTEM.md)
- [巡检小程序（原生约定参照）](../miniprogram/README.md)