// Static homepage content for 泓问.
//
// Deliberately free of `wx` and network calls: WeChat review requires that a
// visitor can browse and experience the service before being asked to log in,
// so the intro and the sample conversation must render with the backend
// unreachable. `SAMPLE_MESSAGES` uses the same shape as the chat page so
// components/message-list can render it (assistant bubbles carry the
// 「AI生成」 label, which the 深度合成-AI问答 rules require).

const SCOPE_TITLE = '仅限内部员工可使用';

const SCOPE_SUB = '访客可先浏览功能介绍与示例问答，授权用户登录后方可使用完整问答服务。';

const AI_NOTICE = '本服务内容由 AI 生成，仅供参考';

const SAMPLE_HINT = '以上为静态示例内容，登录后可发起真实对话。';

const FEATURES = [
  {
    title: '设备排障',
    desc: '描述故障现象或上传现场照片，获得按步骤排查的处理建议。',
  },
  {
    title: '知识问答',
    desc: '检索内部知识库与操作手册，回答设备、系统、流程相关问题。',
  },
  {
    title: '语音助手',
    desc: '语音提问自动转写，双手占用时也能继续咨询。',
  },
];

const SAMPLE_MESSAGES = [
  {
    id: 'sample_q1',
    role: 'user',
    type: 'text',
    content: '门店收银机连不上网，可以先检查什么？',
  },
  {
    id: 'sample_a1',
    role: 'assistant',
    type: 'text',
    content: '可以先确认网线是否插紧、路由器指示灯是否正常，再重启收银机与路由器。若仍无法联网，请联系门店 IT 同事。',
  },
  {
    id: 'sample_q2',
    role: 'user',
    type: 'text',
    content: '小票打印机卡纸了怎么处理？',
  },
  {
    id: 'sample_a2',
    role: 'assistant',
    type: 'text',
    content: '请先断电，沿出纸方向缓慢取出卡纸，检查是否有碎纸残留，最后重新装纸并通电测试。',
  },
];

module.exports = {
  SCOPE_TITLE,
  SCOPE_SUB,
  AI_NOTICE,
  SAMPLE_HINT,
  FEATURES,
  SAMPLE_MESSAGES,
};
