# 泓问小程序 DevTools Automator 运行时测试报告

- 生成时间：2026-12-23T05:44:07.516Z
- AppID：wxd152caad9f9c76ef（品牌「泓问」）
- 自动化端口：ws://localhost:9421（WeChat DevTools，platform=devtools）
- 后端：harness 自有 Django 服务 http://127.0.0.1:8001（共享 dev SQLite 与 SECRET_KEY）
- 汇总：PASS 12 / FAIL 0 / MANUAL 1（共 13 项）

## 环境与 provider 实测说明

- **Qwen/DashScope 账户欠费（Arrearage）**：primary embed（text-embedding-v4）、primary TTS（cosyvoice-v3-flash）、primary ASR（qwen3-asr-flash）调用返回 HTTP 400 Arrearage。
- **Volcengine 正常**：primary text/omni/vision（doubao-seed-2-0-lite-260428）流式聊天实测打通；backup embed（doubao-embedding-vision-251215）用于 triage 种子与匹配；TTS 自动回退到 volcengine/seed-tts-2.0 实测合成成功。
- 因 primary embed 欠费且用户的 :8000 服务不可重启，harness 另起 :8001 服务并以进程级 `PRIMARY_EMBED_MODEL=volcengine/doubao-embedding-vision-251215` 覆盖（**不修改仓库 .env / config/env.js**），客户端经 automator `evaluate` 运行时把 API origin 指向 :8001。
- triage 种子：playbooks=["no-internet"], steps=11, customer_id=40。
- 流式必须连真 Django：`mockWxMethod('request')` 无法伪造 enableChunked 分帧，项 5/8 的打字机与重答均走真实 SSE。

## 逐项结果

| # | 项目 | 方式 | 状态 |
| --- | --- | --- | --- |
| 1 | 首页可浏览 + 自愿登录 (wx.login) | auto | **PASS** |
| 2 | 头像昵称授权已移除 (无 getUserProfile) | auto | **PASS** |
| 3 | 侧边栏可选手机号授权 (getPhoneNumber -> get-phone) | mock | **PASS** |
| 4 | 会话抽屉 CRUD（新建/切换/重命名/删除当前自动 bootstrap） | auto | **PASS** |
| 5 | 流式回复 / quick_replies / 附件预览 | auto | **PASS** |
| 6 | 语音录制（电平/取消/发送/转写/自动朗读） | manual | **MANUAL** |
| 7 | TTS 两路径（speak/stream 与 speak 回退）/ 停止 | mock | **PASS** |
| 8 | 重答 regenerate（仅最新可用 / 失败回滚） | auto | **PASS** |
| 9 | 图片上传（压缩 <=15MB / pending / 随文字 mixed 提交） | mock | **PASS** |
| 10 | 401 刷新（有效 refresh 重试 / 无效 refresh 回登录页） | auto | **PASS** |
| 11 | 刘海屏自定义导航栏 / 胶囊对齐 / 抽屉顶部 | mock | **PASS** |
| 12 | 审核合规：内部范围说明 + 先浏览后登录 + AI 生成显著标识 | auto | **PASS** |
| 13 | 视频直发（pending 视频无文字直接发送 + 历史恢复） | mock | **PASS** |

### 1. 首页可浏览 + 自愿登录 (wx.login) — PASS

- 方式：auto 耗时：22550ms
- 断言/证据：
  - guest: stays on pages/index/index, notice "仅限内部员工可使用", button "微信登录", no token stored
  - doLogin: wx.login -> /auth/wx_login -> chat, session_id=pc_sess_d15a82359ee4, getUserProfile calls=0
  - returning user (stored token): homepage enters chat without any popup
  - loggedOut=1: stays on the browseable homepage, no auto re-login
- 截图：
  - ![01-guest-home.png](screenshots/01-guest-home.png)
  - ![01-chat-after-login.png](screenshots/01-chat-after-login.png)
  - ![01-logged-out-home.png](screenshots/01-logged-out-home.png)

### 2. 头像昵称授权已移除 (无 getUserProfile) — PASS

- 方式：auto 耗时：13861ms
- 断言/证据：
  - source scan clean: pages/index/index.js, pages/index/index.wxml, pages/chat/chat.wxml, utils/api.js, utils/auth.js
  - login path issues no profile authorization and stores no nickname/avatar
  - chat bootstrap session_id=pc_sess_23674dee03e8
- 截图：
  - ![02-no-profile-auth.png](screenshots/02-no-profile-auth.png)

### 3. 侧边栏可选手机号授权 (getPhoneNumber -> get-phone) — PASS

- 方式：mock 耗时：8831ms
- 断言/证据：
  - chat surface has no phone banner; row lives in the drawer and is 267px wide like its siblings; refusing keeps hasPhone=false
  - real backend branch: /auth/get-phone fake code -> HTTP 400 "获取手机号失败"
  - mock success branch: getPhoneNumber:ok -> get-phone 200 -> hasPhone=true, has_phone stored, row hidden
  - MANUAL(真机): 原生手机号授权弹窗不可驱动，需真机扫码在抽屉内点击该行验证真实 code 换取手机号与拒绝路径。
- 截图：
  - ![03-phone-row-in-drawer.png](screenshots/03-phone-row-in-drawer.png)
  - ![03-phone-success.png](screenshots/03-phone-success.png)
- 真机手测：
  - [ ] 真机抽屉内手机号授权弹窗 -> 允许/拒绝两条路径

### 4. 会话抽屉 CRUD（新建/切换/重命名/删除当前自动 bootstrap） — PASS

- 方式：auto 耗时：7587ms
- 断言/证据：
  - new: force_new created session pc_sess_f6a0c16856b7 (previous pc_sess_23674dee03e8)
  - select: tapped .session-item-main -> currentSessionId=pc_sess_23674dee03e8
  - rename: editable modal -> PATCH title="自动化重命名会话" reflected in drawer
  - delete-current: deleted pc_sess_23674dee03e8 -> auto bootstrap currentSessionId=pc_sess_f6a0c16856b7, removed from list
- 截图：
  - ![04-drawer-list.png](screenshots/04-drawer-list.png)
  - ![04-drawer-renamed.png](screenshots/04-drawer-renamed.png)
  - ![04-after-delete-bootstrap.png](screenshots/04-after-delete-bootstrap.png)

### 5. 流式回复 / quick_replies / 附件预览 — PASS

- 方式：auto 耗时：27459ms
- 断言/证据：
  - typewriter: reply 97 chars, 4 incremental growth samples over 93 polls (real SSE deltas)
  - KB empty (no documents ingested) -> used_knowledge_base=false; typewriter still works on pure provider stream
  - quick_replies: triage intake chips [iPad / iPhone | Windows 电脑 | 收银打印机 / AIO | 其他设备]
  - quick_reply tap advanced flow: attachment image + 2 next-step chips
  - attachment preview: wx.previewImage urls=["http://127.0.0.1:8001/api/uploads/triage_assets/ios_wifi_settings.png?access_token=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ
- 截图：
  - ![05-typewriter.png](screenshots/05-typewriter.png)
  - ![05-quick-replies.png](screenshots/05-quick-replies.png)
  - ![05-triage-attachment.png](screenshots/05-triage-attachment.png)
  - ![05-attachment-preview.png](screenshots/05-attachment-preview.png)

### 6. 语音录制（电平/取消/发送/转写/自动朗读） — MANUAL

- 方式：manual 耗时：4740ms
- 断言/证据：
  - composer mounted (input-wrap present, meterBars=null); recording requires a real microphone (simulator has none)
  - 电平算法 estimateVoiceLevel 是 input-bar 组件方法（非导出纯函数），未纳入 vitest；真机验证电平条随音量起伏。
- 截图：
  - ![06-voice-entry.png](screenshots/06-voice-entry.png)
- 真机手测：
  - [ ] 真机扫码（preview-qr.jpg）进入聊天，点击语音入口开始录音
  - [ ] 对着麦克风说话，确认电平条随音量起伏（record-window meter-bar）
  - [ ] 点左侧 × 取消：不产生语音消息；点右侧 ↑ 发送：产生语音消息并转写回填
  - [ ] 确认转写文本作为用户消息提交，且回复自动朗读（autoSpeakReply）

### 7. TTS 两路径（speak/stream 与 speak 回退）/ 停止 — PASS

- 方式：mock 耗时：13462ms
- 断言/证据：
  - speak fallback: /speak -> download -> persisted cache http://usr/tts_tts-automator-msg.mp3 (exists=true); Qwen primary arrears -> Volcengine seed-tts-2.0
  - stop: re-invoking playAssistantSpeech on the active message clears assistantActionState.activeMessageId
  - speak/stream: POST -> http://127.0.0.1:8001/api/v1/hongwen/speak/stream/b2b5ab787d7c48edb56aec89047c2a34 (model dashscope/cosyvoice-v3-flash); GET 200, 41851 bytes, audio/mpeg
  - MANUAL(真机): 模拟器无声卡输出，需真机扫码确认两条路径实际可听、再次点击停止。
- 截图：
  - ![07-tts-cached.png](screenshots/07-tts-cached.png)
  - ![07-tts-stopped.png](screenshots/07-tts-stopped.png)
- 真机手测：
  - [ ] 真机 TTS 可听性（speak/stream 直连与 speak 下载回退）+ 停止

### 8. 重答 regenerate（仅最新可用 / 失败回滚） — PASS

- 方式：auto 耗时：43552ms
- 断言/证据：
  - eligibility: regenerateAssistantMessage(older id) -> false, "仅支持重答最新回复", content unchanged
  - chip tap regenerate: latest 1798004522998_f2ba9f6e77763 re-answered (79 -> 74 chars, real SSE)
  - rollback: mocked wx.request failure -> returns false, content restored to original
- 截图：
  - ![08-regenerated.png](screenshots/08-regenerated.png)
  - ![08-rollback.png](screenshots/08-rollback.png)

### 9. 图片上传（压缩 <=15MB / pending / 随文字 mixed 提交） — PASS

- 方式：mock 耗时：32720ms
- 断言/证据：
  - chooseMedia(album mock) -> real compressImage/saveFile -> http://store/iUkuAGql6ic46a08b807772d47a6952a970f5b138ba0.jpg (21280 bytes <=15MB)
  - upload: real wx.uploadFile /files/upload -> file_id=ddb6e468ec8a418a929e04a45d0abc8d, type=image
  - mixed submit: text + image_file_ids=[ddb6e468ec8a418a929e04a45d0abc8d] -> type mixed SSE reply (312 chars), pending cleared
  - MANUAL(真机): 相册/拍照两条真实入口与系统压缩需真机扫码验证。
- 截图：
  - ![09-pending-media.png](screenshots/09-pending-media.png)
  - ![09-mixed-submitted.png](screenshots/09-mixed-submitted.png)
- 真机手测：
  - [ ] 真机相册/拍照入口 + 系统压缩 <=15MB

### 10. 401 刷新（有效 refresh 重试 / 无效 refresh 回登录页） — PASS

- 方式：auto 耗时：9229ms
- 断言/证据：
  - valid refresh: 401 -> /api/v1/auth/token/refresh/ 200 -> new access stored, request retried OK, stayed on chat
  - invalid refresh: 401 -> refresh fails -> clearTokens + reLaunch '?loggedOut=1', prompt="已退出登录。可重新登录，或继续浏览本页介绍与示例。"
  - post-bounce homepage stays browseable (notice + samples) with no auto re-login
- 截图：
  - ![10-chat-before.png](screenshots/10-chat-before.png)
  - ![10-refresh-ok.png](screenshots/10-refresh-ok.png)
  - ![10-logged-out.png](screenshots/10-logged-out.png)

### 11. 刘海屏自定义导航栏 / 胶囊对齐 / 抽屉顶部 — PASS

- 方式：mock 耗时：8593ms
- 断言/证据：
  - notch metrics: statusBar=47, capsule 48..80 -> inset=47, height=34, panelTop=81; centres hamburger=64, title=64, capsule=64
  - drawer alignment: drawer style="top:81px", mask style="top:81px", drawer top=81
  - adaptivity: statusBar=20, capsule 24..54 -> inset=20, height=38, panelTop=58, hamburger centre=39
  - iOS inflated screenTop=98: inset=59, height=32, panelTop=91, hamburger centre=75 (capsule centre 75)
  - MANUAL(真机): 刘海屏/胶囊按钮实际不遮挡标题、抽屉顶部对齐需真机扫码目视确认。
- 截图：
  - ![11-notch-header.png](screenshots/11-notch-header.png)
  - ![11-notch-drawer.png](screenshots/11-notch-drawer.png)
  - ![11-ios-inflated-screentop.png](screenshots/11-ios-inflated-screentop.png)
- 真机手测：
  - [ ] 真机刘海屏胶囊对齐目视确认

### 12. 审核合规：内部范围说明 + 先浏览后登录 + AI 生成显著标识 — PASS

- 方式：auto 耗时：14524ms
- 断言/证据：
  - guest homepage: notice "仅限内部员工可使用", AI notice "本服务内容由 AI 生成，仅供参考", 2 sample AI labels, 0 dialogs
  - chat page: standing notice "本服务内容由 AI 生成，仅供参考" + 1 per-bubble AI labels
- 截图：
  - ![12-guest-home-compliance.png](screenshots/12-guest-home-compliance.png)
  - ![12-chat-ai-notice.png](screenshots/12-chat-ai-notice.png)

### 13. 视频直发（pending 视频无文字直接发送 + 历史恢复） — PASS

- 方式：mock 耗时：13585ms
- 断言/证据：
  - upload: real wx.uploadFile /files/upload -> file_id=20b745cb73574b2e971695333f038c4f, type=video, no text draft
  - direct send: no text, video_file_ids=[20b745cb73574b2e971695333f038c4f] -> mixed SSE reply (129 chars), pending cleared
  - history restore: type video row -> normalized type=video with filePath (no [object Object])
  - MANUAL(真机): 相册/拍摄视频两条真实入口与系统缩略图需真机扫码验证。
- 截图：
  - ![13-pending-video.png](screenshots/13-pending-video.png)
  - ![13-video-direct-sent.png](screenshots/13-video-direct-sent.png)
- 真机手测：
  - [ ] 真机相册/拍摄视频入口 + 系统缩略图

## 真机手测清单（preview QR）

- preview QR：未生成 — preview failed (status 1): qq.com/miniprogram/dev/devtools/ci.html"}

--- IP whitelist (WeChat errCode -10008) ---
Detected source IP: 220.196.194.190
The MP console has 小程序代码上传 → IP白名单 enabled. Fix ONE of:
  1) Turn the IP whitelist OFF - recommended for dev machines whose
     public IP rotates; or
  2) Add the IP above at mp.weixin.qq.com → 开发管理 → 开发设置 →
     小程序代码上传.
After changing the setting, re-run:  npm run preview

- 生成命令：`npm run preview` 走 miniprogram-ci，会被本 appid 的上传 IP 白名单挡下（errCode -10008）；改用 DevTools HTTP `/v2/preview`（详见 README 发布章节）。
- 需真机配合的项：
  - [ ] 项 2：登录全程无头像/昵称授权弹窗（该流程已移除）。
  - [ ] 项 3：抽屉内「授权手机号（可选）」原生弹窗，允许与拒绝两条路径。
  - [ ] 项 6：录音电平条随音量起伏、取消/发送两条路径、转写回填、自动朗读。
  - [ ] 项 7：TTS 两条路径实际可听、再次点击停止。
  - [ ] 项 9：相册/拍照真实入口与系统压缩 <=15MB。
  - [ ] 项 11：刘海屏胶囊按钮不遮挡标题、抽屉顶部对齐目视确认。
  - [ ] 项 12：全新用户首屏即见「仅限内部员工可使用」与示例问答、无自动跳转；聊天页 AI 说明常驻可见。
  - [ ] 项 13：相册/拍摄视频真实入口与系统缩略图。

## 复跑

```bash
cd hongwen-miniprogram
node tests/automation/run-all.js          # 全部 13 项
node tests/automation/run-all.js 05 08    # 子集
npm test                                  # vitest 纯逻辑仍须绿
```
