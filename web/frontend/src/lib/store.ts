import type { UploadedFile, ChatQuestion, IdeaStats, TopicRef } from './api';

export interface BreakdownMeta {
  title?: string;
  url?: string;
  author?: string;
  duration?: number;
  stats?: IdeaStats;
  transcript?: string;
  transcriptSource?: string;
  commentsCount?: number;
  watchVideo?: boolean;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  agentContent?: string; // 仅发给 Agent 的增强消息（如附件路径），不在对话页面展示
  attachments?: UploadedFile[]; // 结构化附件引用；请求/重试用，同时在用户消息上方展示缩略图/文件名
  breakdownMeta?: BreakdownMeta; // 爆款拆解随带的视频元信息与口播预览
  thinking?: string;   // 模型思考过程（隐思考），流式结束后持久保留
  activity?: string;   // 工具/执行活动步骤（换行分隔），持久保留
  questions?: ChatQuestion[];
}

export interface ChatSession {
  material?: TopicRef;
  id: string;
  title: string;
  messages: ChatMessage[];
  persona?: string;
  created: number;
  sessionKey?: string;  // OpenClaw 的 session key，用于后端删除
  pendingTurnId?: string; // 进行中的可重连 job；浏览器重开后继续按 eventId 续流
  archived?: boolean;   // 归档：从 History 主列表移到「已归档」区
}

/** 进行中的流式状态（存于 App，不随页面切换/ChatPage 卸载而丢失）。 */
export interface StreamState {
  content: string;
  thinking: string;
  activity: string;
  stillWorking?: string;   // 防呆心跳提示（未卡住）；独立于 activity，不覆盖真实状态
  questions: ChatQuestion[];   // ask_user 问答题卡片（进行中）
  // ---- 思考进度行用（ChatPage/ThinkProgress 只读）----
  startedAt?: number;      // 本轮开始的 epoch ms：由 App 写入，切页/重挂载都不重置计时
  thinkingTotal?: number;  // 本轮累计收到的思考字符数（thinking 只留最后 4000 字，计数不受截断影响）
  lastChunkAt?: number;    // 最近一次收到真实流事件（token/thinking/activity/progress）的 epoch ms，用于「静默 xx 秒」
  progress?: string;       // 流式期间的实时增量（后端 commentary_update 前缀差分，见 app.py _handle）；
                           // 只喂进度行，不进最终消息，所以不会与正文重复
  steps?: ThinkStep[];     // 工具调用流水（SSE steps 事件）：真正回答「进行到第几步」
}

/** 一步工具调用（后端从 openclaw 审计库轮询出来，见 app.py _read_tool_steps）。 */
export interface ThinkStep {
  id: string;
  name: string;
  status: string;          // running | ok | succeeded | failed | ...
  dur_ms?: number | null;
}

/** 发布中心草稿：持久化到 localStorage，切页/刷新都不丢。 */
export interface PublishDraft {
  title: string;
  body: string;
  platforms: string[];
  overrides: Record<string, string>;
  tags: string;   // 话题标签，逗号分隔（小红书绑话题；其它平台按需写入）
}
const PUBLISH_KEY = 'easel_publish_draft';
const PREVIOUS_BRAND = ['post', 'craft'].join('');

function readMigratedLocalValue(key: string, suffix: string): string | null {
  const current = localStorage.getItem(key);
  if (current !== null) return current;
  const previousKey = `${PREVIOUS_BRAND}_${suffix}`;
  const previous = localStorage.getItem(previousKey);
  if (previous !== null) {
    localStorage.setItem(key, previous);
    localStorage.removeItem(previousKey);
  }
  return previous;
}

const PUBLISH_DEFAULT: PublishDraft = {
  title: '', body: '', platforms: ['xiaohongshu', 'douyin'], overrides: {}, tags: '',
};
export function loadPublishDraft(): PublishDraft {
  try {
    const raw = readMigratedLocalValue(PUBLISH_KEY, 'publish_draft');
    if (!raw) return { ...PUBLISH_DEFAULT };
    return { ...PUBLISH_DEFAULT, ...(JSON.parse(raw) as PublishDraft) };
  } catch {
    return { ...PUBLISH_DEFAULT };
  }
}
export function savePublishDraft(d: PublishDraft): void {
  try { localStorage.setItem(PUBLISH_KEY, JSON.stringify(d)); } catch { /* quota */ }
}

const STORAGE_KEY = 'easel_sessions';
const ACTIVE_KEY = 'easel_active_session';
const MAX_SESSIONS = 100;
const TITLE_MAX_CHARS = 24;

/** 上次活跃会话 id：重开网页时据此续接上次对话（而不是丢进新空会话）。 */
export function loadActiveId(): string | null {
  try { return readMigratedLocalValue(ACTIVE_KEY, 'active_session'); } catch { return null; }
}
export function saveActiveId(id: string | null): void {
  try {
    if (id) localStorage.setItem(ACTIVE_KEY, id);
    else localStorage.removeItem(ACTIVE_KEY);
  } catch { /* quota */ }
}

function generateId(): string {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}

export function loadSessions(): ChatSession[] {
  try {
    const raw = readMigratedLocalValue(STORAGE_KEY, 'sessions');
    if (!raw) return [];
    const sessions = (JSON.parse(raw) as ChatSession[]).filter((s) => s && typeof s === 'object' && s.id);
    // 兼容旧版本：附件内部指令曾被直接存进用户消息，加载时拆出并隐藏。
    // 防御：损坏/缺字段的会话（旧版写入或写中断）恢复成可用形态，绝不让渲染期崩。
    return sessions.map((session) => ({
      ...session,
      messages: Array.isArray(session.messages)
        ? session.messages.map((message) => {
            let out = message;
            if (out?.role === 'user' && !out.agentContent && out.content?.includes('【附件素材】')) {
              const [visible = ''] = out.content.split('【附件素材】', 1);
              out = { ...out, content: visible.trim(), agentContent: out.content };
            }
            // 旧版本把步骤对象直接 join 成字符串，「执行过程」落盘的是一排 [object Object]。
            // 这些行没有信息量，读回来时清掉（其余真正的活动文案照旧保留）。
            if (typeof out?.activity === 'string' && out.activity.includes('[object Object]')) {
              const lines = out.activity.split('\n')
                .filter((line) => line.trim() && line.trim() !== '[object Object]');
              out = { ...out, activity: lines.length ? lines.join('\n') : undefined };
            }
            return out;
          })
        : [],
    }));
  } catch {
    return [];
  }
}

/** 保存前清理：只保留最新 1 个空会话（避免空会话无限堆积），并封顶总数。 */
function prune(sessions: ChatSession[]): ChatSession[] {
  let keptEmpty = false;
  const pruned = sessions.filter((s) => {
    if (s.messages.length > 0 || s.material) return true;
    if (keptEmpty) return false;
    keptEmpty = true;
    return true;
  });
  return pruned.slice(0, MAX_SESSIONS);
}

/** 只写浏览器本地（拉取后用，避免又推回去形成来回）。 */
function writeLocal(sessions: ChatSession[]): boolean {
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(prune(sessions))); return true; }
  catch {
    if (typeof window !== 'undefined') queueMicrotask(() => window.dispatchEvent(new Event('easel-session-save-error')));
    return false;
  }
}

/** 按 id 合成一份：两边都有的会话，取消息多的那个（聊到一半的那份不会赢）。 */
function mergeSessions(a: ChatSession[], b: ChatSession[]): ChatSession[] {
  const byId = new Map<string, ChatSession>();
  for (const s of [...a, ...b]) {
    if (!s || typeof s !== 'object' || !s.id) continue;
    const prev = byId.get(s.id);
    if (!prev || (s.messages?.length ?? 0) >= (prev.messages?.length ?? 0)) byId.set(s.id, s);
  }
  return [...byId.values()].sort((x, y) => (y.created || 0) - (x.created || 0));
}

const SYNC_URL = '/api/sessions/sync';
let pushTimer: ReturnType<typeof setTimeout> | null = null;
let pushRetry = 0;
/** 已经删掉、还没告诉后端的会话 id。见 markSessionDeleted。 */
let pendingRemoved = new Set<string>();

/**
 * 删了一条会话，告诉后端"这个 id 是删掉的"。
 *
 * 后端是按 id 取并集的（为了不被空页面顶掉全部历史），所以光推一份"没有它"的
 * 列表删不掉——盘上那份会被合回来，下一台设备一拉就复活。删除必须单独记一笔。
 */
export function markSessionDeleted(id: string): void {
  if (id) pendingRemoved.add(id);
}

/**
 * 真正发出去。失败要重试，别吞掉。
 *
 * 【2026-11-08 修复】这里原来带 keepalive: true —— 浏览器对 keepalive 请求体
 * 有 64 KB 硬上限，超了直接抛错、请求根本不会发出。聊天记录一多（二十几轮就够）
 * 整份推送就永远失败，而失败又被 catch 静默吃掉：电脑上聊得好好的，手机上只看到
 * 最早的几句，越用越不同步。去掉 keepalive 就没这个上限。
 */
function doPush(payload: string): void {
  fetch(SYNC_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: payload,
  }).then((r) => {
    if (!r.ok) throw new Error(`sync ${r.status}`);
    pushRetry = 0;
  }).catch(() => {
    // 后端没起来 / 网抖一下：退避重试，最多 5 次。旧快照重推也安全——
    // 后端按 id 取并集、同一条留消息多的那份，不会被旧数据顶掉。
    if (pushRetry < 5) {
      pushRetry += 1;
      setTimeout(() => doPush(payload), 1500 * pushRetry);
    }
  });
}

/** 推一份到后端（电脑上存着），手机和电脑看到的就是同一份。防抖 600ms。 */
export function pushSessions(sessions: ChatSession[]): void {
  try {
    if (pushTimer) clearTimeout(pushTimer);
    pushTimer = setTimeout(() => {
      pushTimer = null;
      let payload: string;
      const removedIds = [...pendingRemoved];
      try {
        payload = JSON.stringify({ sessions: prune(sessions), removedIds });
      } catch {
        return;   // 序列化炸了就别推，本地那份还在
      }
      // 发出去了才清；失败会拿同一份 payload 重试，墓碑不会丢。
      pendingRemoved.clear();
      doPush(payload);
    }, 600);
  } catch { /* ignore */ }
}

/** 从后端拉一份并和本地合并，返回合并结果（后端不可用时返回 null）。 */
export async function pullSessions(): Promise<ChatSession[] | null> {
  try {
    const r = await fetch(SYNC_URL, { cache: 'no-store' });
    if (!r.ok) return null;
    const data = (await r.json()) as {
      sessions?: ChatSession[];
      deleted?: Record<string, number>;
    };
    const remote = Array.isArray(data?.sessions) ? data.sessions : [];
    // 后端记着"哪些被删了"。别的设备删掉的，这台也要真的删掉，
    // 否则本地那份会在下一次推送里把它又送回去。
    const deleted = (data?.deleted && typeof data.deleted === 'object') ? data.deleted : {};
    const merged = mergeSessions(loadSessions(), remote).filter((s) => !deleted[s.id]);
    writeLocal(merged);
    // 本地比后端"多"就补推一次。多有两种：多了会话，或者同一条会话本地消息更多。
    // 只看条数会漏掉后一种——那台机器的旧记录就永远上不去，两个地址看起来对不上。
    const remoteCount = new Map(remote.map((s) => [s.id, s.messages?.length ?? 0] as const));
    const hasMore =
      merged.length > remote.length ||
      merged.some((s) => (s.messages?.length ?? 0) > (remoteCount.get(s.id) ?? 0));
    if (hasMore) pushSessions(merged);
    return merged;
  } catch {
    return null;
  }
}

export function saveSessions(sessions: ChatSession[]): boolean {
  const saved = writeLocal(sessions);
  pushSessions(sessions);
  return saved;
}

export function createSession(persona?: string): ChatSession {
  return {
    id: generateId(),
    title: 'New Chat',
    messages: [],
    persona,
    created: Date.now(),
  };
}

type TitleIntent = 'issue' | 'create' | 'optimize' | 'publish' | 'inspect' | 'general';

function titleIntent(text: string): TitleIntent {
  // 明确请求比“有点问题”更能表达用户意图，所以 issue 放在最后。
  if (/(?:优化|改进|调整|完善|增强|多样|随机)/.test(text)) return 'optimize';
  if (/(?:发布|投稿|分发)|(?:上传.*(?:平台|账号|小红书|抖音|B站|bilibili))/i.test(text)) return 'publish';
  if (/(?:制作|生成|创建|设计|写一|做一|剪辑|合成)/.test(text)) return 'create';
  if (/(?:检查|排查|分析|看看|查看|确认|什么逻辑)/.test(text)) return 'inspect';
  if (/(?:bug|修复|解决|问题|异常|报错|失败|卡住|断开|不对|不生效|混乱|拉伸)/i.test(text)) return 'issue';
  return 'general';
}

function semanticTopic(text: string, fallback: string): string {
  if (/(?:历史)?会话.*(?:命名|标题|主题|名字)|(?:命名|标题|主题|名字).*(?:历史)?会话/.test(text)) return '历史会话标题';
  if (/(?:模型)?回答(?:完成|完).*?(?:运行|断开)|(?:运行|断开).*?(?:模型)?回答(?:完成|完)/.test(text)) return '对话完成状态';
  if (/(?:paper-explainer|paper explainer).*(?:skill|逻辑|流程)|(?:skill|逻辑|流程).*(?:paper-explainer|paper explainer)/i.test(text)) return 'paper-explainer 逻辑';
  if (/(?:论文|paper).*(?:ppt|slide).*(?:拉伸|移动|缩放|画面)|(?:拉伸|移动|缩放).*(?:ppt|slide)/i.test(text)) return '论文 PPT 画面';
  if (/(?:论文|paper).*(?:ppt|slide|幻灯|讲解)|(?:ppt|slide|幻灯).*(?:论文|paper)/i.test(text)) return '论文讲解 PPT';
  if (/(?:附件|素材).*(?:上传|重名|多个|显示|隐藏)|(?:上传|重名).*(?:附件|素材)/.test(text)) return '附件上传';
  if (/(?:小红书|xhs).*种草.*文案/i.test(text)) return '小红书种草文案';
  if (/(?:小红书|xhs).*(?:文案|笔记|卡片)/i.test(text)) return '小红书内容';
  if (/交接文档.*项目|项目.*交接文档/.test(text)) return '项目交接';
  if (/视频.*(?:横版|竖版|画幅)|(?:横版|竖版|画幅).*视频/.test(text)) return '视频画幅';
  if (/配置.*模型|模型.*配置/.test(text)) return '模型配置';

  const quoted = text.match(/[「『“"]([^」』”"]{2,24})[」』”"]/u)?.[1];
  if (quoted && /(?:围绕|关于|选题|主题|热点)/.test(text)) return quoted.trim();

  const publishTarget = text.match(/^(?:把|将)?(.{2,18}?)(?:发布|投稿|分发)(?:到|至|去|给)/)?.[1];
  if (publishTarget) return publishTarget.trim();

  return fallback
    .replace(/^(?:做|制作|生成|创建|设计|写|检查|排查|分析|优化|改进|调整|修复)(?:一个|一条|一份|个|条|份)?/, '')
    .replace(/(?:有个|出现了?|遇到)?\s*(?:bug|问题|异常|报错|有点乱).*$/i, '')
    .replace(/[，,、：:\s]+$/g, '')
    .trim() || fallback;
}

function cleanTitleClause(value: string): string {
  return value
    .replace(/^(?:(?:然后|还有|另外|对了|那个|嗯|就是|首先|先说一下|麻烦你?|请问|请你?|能不能|能否|是否可以|可不可以|你能否|你可以|我想(?:要|让你)?|想让你|帮忙|帮我|给我|先|看看|看一下|看下|查一下|查下|确认一下|确认下|我发现|我觉得)[，,、：:\s]*)+/g, '')
    .replace(/^(?:现在|目前|当前)的?/g, '')
    .replace(/[吗么呢吧啊呀哦]+[？?！!。.]?$/g, '')
    .trim();
}

function chooseFocusClause(text: string): string {
  const clauses = text.split(/[。！？?!；;\n，,]/).map(cleanTitleClause).filter(Boolean);
  if (!clauses.length) return text;
  const domain = /(?:skill|paper-explainer|会话|历史|标题|命名|附件|素材|论文|ppt|slide|视频|字幕|配音|发布|小红书|抖音|图片|模型|配置|项目|页面|前端)/i;
  const action = /(?:优化|修复|改进|调整|制作|生成|创建|发布|分析|排查|检查)/;
  return clauses.reduce((best, clause) => {
    const score = (domain.test(clause) ? 4 : 0) + (action.test(clause) ? 2 : 0)
      - (/(?:有可能|是不是|为什么|怎么回事|有点)/.test(clause) ? 1 : 0)
      - Math.max(0, Array.from(clause).length - 28) / 20;
    const bestScore = (domain.test(best) ? 4 : 0) + (action.test(best) ? 2 : 0)
      - (/(?:有可能|是不是|为什么|怎么回事|有点)/.test(best) ? 1 : 0)
      - Math.max(0, Array.from(best).length - 28) / 20;
    return score > bestScore ? clause : best;
  }, clauses[0]);
}

/** 从首条提问提取“主题对象 + 动作”；确定性生成，不请求模型或后端。 */
export function generateSessionTitle(message: string, _seed = message): string {
  const attachmentMarker = '【附件素材】';
  const [question = '', attachmentBlock = ''] = message.split(attachmentMarker, 2);
  let text = question
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

  if (!text && attachmentBlock) {
    const path = attachmentBlock.match(/outputs\/([^\s]+)/)?.[1] || '';
    const filename = path.split('/').pop() || '上传素材';
    text = `处理附件 ${filename}`;
  }

  text = cleanTitleClause(text);
  const focusClause = chooseFocusClause(text);
  const baseTitle = focusClause
    .replace(/^(.+?)配置的?是什么模型$/i, '$1模型配置')
    .replace(/^对(.+?)进行/g, '$1')
    .replace(/然后(?:再)?(?:对)?/g, '')
    .replace(/进行|这个|一下/g, '')
    .replace(/(?:怎么|如何|怎样)(?:去)?/g, '')
    .replace(/(?:是不是|是否|是什么|有哪些|有啥)$/g, '')
    .replace(/[吗么呢吧啊呀]+$/g, '')
    .replace(/[，,、：:\s]+$/g, '')
    .trim();

  const core = Array.from(semanticTopic(text, baseTitle || '新对话'))
    .slice(0, 18).join('')
    .replace(/(?:问题排查|故障分析|异常|问题|优化|改进|分析|检查|制作|生成|发布)$/g, '')
    .trim() || '新对话';
  const intent = titleIntent(text);
  const titles: Record<TitleIntent, string> = {
    issue: `${core}问题排查`,
    create: /(?:文案|脚本|方案)$/.test(core) ? core : `${core}制作`,
    optimize: `${core}优化`,
    publish: `${core}发布`,
    inspect: `${core}分析`,
    general: core,
  };
  const title = titles[intent] || core;
  const chars = Array.from(title);
  return chars.length > TITLE_MAX_CHARS
    ? `${chars.slice(0, TITLE_MAX_CHARS).join('')}…`
    : title;
}

export function updateSessionTitle(session: ChatSession): void {
  const first = Array.isArray(session.messages) ? session.messages[0] : undefined;
  if (first && session.title === 'New Chat') {
    session.title = generateSessionTitle(first.content || '', session.id);
  }
}
