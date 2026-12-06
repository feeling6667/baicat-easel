import { useState, useEffect, useCallback, useRef } from 'react';
import Sidebar from './components/Sidebar';
import type { Page } from './components/Sidebar';
import ChatPage from './components/ChatPage';
import SkillPage from './components/SkillPage';
import OutputsPage from './components/OutputsPage';
import AccountsPage from './components/AccountsPage';
import ProfilePage from './components/ProfilePage';
import DashboardPage from './components/DashboardPage';
import TrendsPage from './components/TrendsPage';
import CalendarPage from './components/CalendarPage';
import IdeasPage from './components/IdeasPage';
import ArenaPage from './components/ArenaPage';
import type { ArenaLaunchPayload } from './components/ArenaPage';
import PublishPage from './components/PublishingPage';
import DouyinPage from './components/DouyinPage';
import OverseasPage from './components/OverseasPage';
import SubNav from './components/SubNav';
import OnboardingWizard from './components/OnboardingWizard';
import SettingsPanel from './components/SettingsPanel';
import { fetchStatus, fetchPersonas, streamChat, fetchLastTurn, stopChat, fetchModels, warmChat, readLink } from './lib/api';
import type { PersonaItem, UploadedFile, ChatQuestion, TopicRef, LinkReadResult } from './lib/api';
import { availablePersona, parsePersonas } from './lib/personas';
import { questionStatus } from './lib/api';
import { deleteSession as deleteRemoteSession } from './lib/api';
import {
  loadSessions,
  saveSessions,
  pullSessions,
  markSessionDeleted,
  createSession,
  updateSessionTitle,
  loadActiveId,
  saveActiveId,
} from './lib/store';
import type { ChatSession, ChatMessage, StreamState, ThinkStep, BreakdownMeta } from './lib/store';
import { stepLines } from './components/ThinkProgress';

const ONBOARDING_SEEN_KEY = 'easel_onboarding_seen';

/** 拼「做内容」的提示词：带上选题元信息 + 从链接读到的原文，直接进新版 baicatcha 多模型并发比稿流水线。 */
function buildTopicPrompt(topic: TopicRef, link: LinkReadResult | null): string {
  const title = (topic.title || '').trim();
  const note = (topic.note || '').trim();
  const meta = [
    `请使用 baicatcha 技能，围绕下面这条素材做抖音彩铅图文故事（多模型并发比稿）：`,
    `【素材/标题】${title || '未命名'}`,
    topic.url ? `原内容链接：${topic.url}` : '',
    topic.source ? `来源：${topic.source}` : '',
    note ? `我的备注：${note.slice(0, 800)}` : '',
  ].filter(Boolean).join('\n');

  let body = '';
  const text = (link?.text || '').trim();
  if (link?.ok && text) {
    const label = link.transcript
      ? `口播文案（自动转写，可能有同音错字：${link.title || title}）`
      : `原文内容（自动抓取：${link.title || title}）`;
    body = `\n\n【已从链接读取到的${label}】\n${text.slice(0, 6000)}\n【文案结束】`;
  } else if (topic.url) {
    const why = link?.error ? `：${link.error}` : '';
    body = `\n\n（没能自动读到链接里的内容${why}。若上面【素材/标题】本身已含完整故事正文可直接用；若只剩一句空标题且无正文，直接提醒我补正文或换素材，不要凭空脑补编造剧情。）`;
  }

  const ask = [
    '',
    '请严格按以下新版流程执行（不要绕路去调 skill-carousel-planner、social-content 或 copywriting，也不要写长篇大论的赛道评估报告）：',
    '1. 若素材只有空壳标题且没有真实故事正文，先停下来提示我补素材；若有完整故事正文，立刻用 `viral_pipeline.py ingest` 落盘，再直接跑多模型并发比稿：`arena.py run --dir "<DIR>"`（默认同时调 GLM-5.4 / 豆包 / Qwen4-Max / DeepSeek-V4.1 / AGY-Gemini-4-Neon 五个模型，各自对照 `references/story-examples.md` 5 种味型先写 300-500 字连贯大白话故事，再切 10-16 页分镜并写抖音配文）。',
    '2. 必须遵守新版排版与反套路红线：P1 封面旁白 25-35 字；人物开口说的话一律只放嘴边气泡框（dialogues），顶部旁白绝不重复写引号台词；图和配文分工不复述；忠于素材真实结局，不瞎编反转、不强行治愈；自动过 `copy_gate` + `structure_gate` 双闸门（V1-V6 结构轮换、零治愈黑名单、零“不是A而是B”反衬式重构）。',
    '3. 先不要生图、也不要发布。直接把 5 个模型的比稿成绩单（耗时、分配结构、双闸门通过情况、各自优缺点辣评）和各版核心故事/配文摘要整理给我挑选；等我回复“采纳第 X 份”后，再跑 `arena.py pick` 落盘并进入后续生图。',
  ].join('\n');

  return meta + body + ask;
}

function onboardingSeen(): boolean {
  const current = localStorage.getItem(ONBOARDING_SEEN_KEY);
  if (current) return true;
  const previousKey = `${['post', 'craft'].join('')}_onboarding_seen`;
  const previous = localStorage.getItem(previousKey);
  if (previous) {
    localStorage.setItem(ONBOARDING_SEEN_KEY, previous);
    localStorage.removeItem(previousKey);
    return true;
  }
  return false;
}

export default function App() {
  const [currentPage, setCurrentPage] = useState<Page>('dashboard');
  const [personas, setPersonas] = useState<PersonaItem[]>([]);
  const [personasLoaded, setPersonasLoaded] = useState(false);
  const personaRequestId = useRef(0);
  const refreshPersonas = useCallback(async () => {
    const id = ++personaRequestId.current;
    const list = await fetchPersonas();
    if (personaRequestId.current !== id) return null;
    setPersonas(list);
    setPersonasLoaded(true);
    return list;
  }, []);
  const [requestedPersona, setSelectedPersona] = useState('');
  const selectedPersona = availablePersona(requestedPersona, personasLoaded ? personas : null);
  const [sessions, setSessions] = useState<ChatSession[]>(() => loadSessions());
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [gatewayStatus, setGatewayStatus] = useState('connecting');
  const [apiDirect, setApiDirect] = useState(false);
  const [agentRuntime, setAgentRuntime] = useState('openclaw');
  const [showRecommend, setShowRecommend] = useState(false);
  const [showWizard, setShowWizard] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  // 装完还没配模型时，首开要把用户直接带到模型设置页（安装脚本不再在终端问 Key）
  const [needModelSetup, setNeedModelSetup] = useState(false);
  // 对话页输入框旁的模型下拉当前值（本机补丁）。空串 = 用 openclaw.json 的默认模型。
  // 真实来源在后端 .env（EASEL_AGENT_MODEL），这里只是镜像；挂载时同步一次。
  const [model, setModel] = useState('');
  const [breakdownMode, setBreakdownMode] = useState(false);
  const [arenaLaunch, setArenaLaunch] = useState<ArenaLaunchPayload | null>(null);
  const warmInFlight = useRef(new Map<string, Promise<void>>());
  const warmedSessions = useRef(new Set<string>());

  // focus/首次输入只触发异步预热，绝不 await 阻塞输入；失败后下次 focus 可重试。
  const requestWarm = useCallback((sessionId: string) => {
    if (warmedSessions.current.has(sessionId) || warmInFlight.current.has(sessionId)) return;
    const pending = (async () => {
      try {
        const result = await warmChat(sessionId);
        if (result.warmed) warmedSessions.current.add(sessionId);
      } catch { /* 预热失败不影响正常发送 */ }
      finally { warmInFlight.current.delete(sessionId); }
    })();
    warmInFlight.current.set(sessionId, pending);
    void pending;
  }, []);

  const [sessionSaveError, setSessionSaveError] = useState(false);
  useEffect(() => {
    const onSaveError = () => setSessionSaveError(true);
    window.addEventListener('easel-session-save-error', onSaveError);
    return () => window.removeEventListener('easel-session-save-error', onSaveError);
  }, []);

  // 对话里的「产物路径 → 内容库」跳转：linkifyOutputs 把目录路径生成为
  // `#/outputs/<路径>` 锚点，这里监听 hashchange 切页并带上下文，随后清掉 hash
  // （不污染地址栏与前进/后退历史）。
  const [outputsJump, setOutputsJump] = useState('');
  useEffect(() => {
    const onHash = () => {
      const m = window.location.hash.match(/^#\/outputs\/(.+)$/);
      if (!m) return;
      let path = m[1];
      try { path = decodeURIComponent(path); } catch { /* 保留原样 */ }
      setOutputsJump(path);
      setCurrentPage('outputs');
      window.history.replaceState(null, '', window.location.pathname + window.location.search);
    };
    window.addEventListener('hashchange', onHash);
    onHash();
    return () => window.removeEventListener('hashchange', onHash);
  }, []);
  const clearOutputsJump = useCallback(() => setOutputsJump(''), []);

  // 内容日历 → 内容库：把某条排期/活动的产出物在「内容库」里定位打开。
  // 接受 `outputs/xxx`、`xxx` 或文件路径，统一剥掉 `outputs/` 前缀后交给 OutputsPage 的 jumpPath。
  const openArtifact = useCallback((path: string) => {
    const rel = String(path || '').trim()
      .replace(/^\.?\/*/, '')      // 去前导 ./ 与 /
      .replace(/^outputs\//i, ''); // 去 outputs/ 前缀（OutputsPage 用的是 outputs 相对路径）
    if (!rel) return;
    setOutputsJump(rel);
    setCurrentPage('outputs');
  }, []);

  // 挂载时决定进哪个会话。规则：
  //  - 同一标签刷新（sessionStorage 记着本标签的会话）→ 直接续上（同标签不算冲突）。
  //  - 新开标签/窗口 → 若「上次活跃会话」正被另一个存活标签占用（跨标签 BroadcastChannel 探测），
  //    则开一个新会话，避免两个窗口撞同一会话 → openclaw 并发 takeover 崩溃（后端还有 flock 兜底）。
  //  - 否则续上上次会话（保留「关页重开续接」的体验）。
  const TAB_SESSION_KEY = 'easel_tab_session';
  useEffect(() => {
    const existing = loadSessions();
    let ch: BroadcastChannel | null = null;
    try { ch = new BroadcastChannel('easel-session'); } catch { ch = null; }

    const settle = (id: string, sess: ChatSession[]) => {
      setSessions(sess);
      setActiveSessionId(id);
      const s = sess.find((x) => x.id === id);
      if (s) setSelectedPersona(s.persona || '');
      try { sessionStorage.setItem(TAB_SESSION_KEY, id); } catch { /* ignore */ }
      ch?.postMessage({ type: 'claim', sessionId: id });
    };
    const openNew = (sess: ChatSession[]) => {
      const ns = createSession();
      const updated = [ns, ...sess];
      saveSessions(updated);
      settle(ns.id, updated);
    };

    // 持久监听：别的标签问「谁在用会话 X」时，若正是本标签当前会话就应答 owned
    const onMsg = (e: MessageEvent) => {
      const d = e.data as { type?: string; sessionId?: string } | null;
      if (d?.type === 'query' && d.sessionId && d.sessionId === activeIdRef.current) {
        ch?.postMessage({ type: 'owned', sessionId: d.sessionId });
      }
    };
    ch?.addEventListener('message', onMsg);

    // 1) 本标签刷新：续本标签原会话
    let tabOwn: string | null = null;
    try { tabOwn = sessionStorage.getItem(TAB_SESSION_KEY); } catch { tabOwn = null; }
    if (tabOwn && existing.find((s) => s.id === tabOwn)) {
      settle(tabOwn, existing);
      return () => { ch?.removeEventListener('message', onMsg); ch?.close(); };
    }

    // 2) 新标签：候选=上次活跃会话；先跨标签问有没有别的活标签占着它
    const lastId = loadActiveId();
    const candidate = lastId && existing.find((s) => s.id === lastId) ? lastId : null;
    if (candidate && ch) {
      let taken = false;
      const probe = (e: MessageEvent) => {
        const d = e.data as { type?: string; sessionId?: string } | null;
        if (d?.type === 'owned' && d.sessionId === candidate) taken = true;
      };
      ch.addEventListener('message', probe);
      ch.postMessage({ type: 'query', sessionId: candidate });
      const t = setTimeout(() => {
        ch?.removeEventListener('message', probe);
        if (taken) openNew(existing);      // 另一个窗口在用 → 开新会话
        else settle(candidate, existing);  // 没人占 → 续上
      }, 250);
      return () => { clearTimeout(t); ch?.removeEventListener('message', probe); ch?.removeEventListener('message', onMsg); ch?.close(); };
    }

    // 3) 无候选 / 不支持 BroadcastChannel：退化为原逻辑（复用空会话或新建；后端 flock 兜底防崩）
    if (candidate) {
      settle(candidate, existing);
    } else {
      const empty = existing.find((s) => s.messages.length === 0);
      if (empty) settle(empty.id, existing);
      else openNew(existing);
    }
    return () => { ch?.removeEventListener('message', onMsg); ch?.close(); };
  }, []);

  // 持久化当前活跃会话 id，重开网页据此续接上次对话（修复"今天再问就忘了"）。
  // 仅在非空时写：避免挂载首刷 activeSessionId 尚为 null 时误清掉已存的 id。
  // 同时更新本标签的 sessionStorage 标记：手动切会话/新建后刷新本标签仍续在正确会话上。
  useEffect(() => {
    if (activeSessionId) {
      saveActiveId(activeSessionId);
      try { sessionStorage.setItem(TAB_SESSION_KEY, activeSessionId); } catch { /* ignore */ }
    }
  }, [activeSessionId]);

  // 已有会话仍在打开时预热；全新空会话等输入框 focus/首次输入，避免白建进程。
  useEffect(() => {
    if (!activeSessionId) return;
    const current = sessions.find((session) => session.id === activeSessionId);
    if (!current || current.messages.length === 0) return;
    const timer = window.setTimeout(() => requestWarm(activeSessionId), 400);
    return () => window.clearTimeout(timer);
  }, [activeSessionId, sessions, requestWarm]);

  // Fetch status on mount — 真实反映 gateway 状态 + 首次引导检测
  useEffect(() => {
    let active = true;
    const initialPersonaRequest = personaRequestId.current + 1;
    // The profile list remains available even if the broader status request fails.
    const profileList = refreshPersonas().catch(() => null);
    const invalidateProfiles = () => { personaRequestId.current++; };
    // 先问 bootstrap：模型没配好时，画像推荐弹窗要让位 —— 一次只问用户一件事，
    // 而且画像配得再好，没有模型也对话不了。
    const bootstrap = fetch('./api/settings/bootstrap')
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null);

    Promise.all([fetchStatus(), bootstrap, profileList])
      .then(([data, boot, list]) => {
        if (!active) return;
        const current = personaRequestId.current === initialPersonaRequest;
        if (list === null && current) {
          try {
            setPersonas(parsePersonas(data.personas));
            setPersonasLoaded(true);
          } catch { /* 未验证的响应不能作为空画像列表。 */ }
        }
        setGatewayStatus(data.gateway ? 'connected' : 'disconnected');
        setApiDirect(data.transport === 'api');
        setAgentRuntime(data.runtime || 'openclaw');
        const unconfigured = !!boot && boot.modelConfigured === false;
        if (unconfigured) {
          // 直接打开设置面板（它默认就停在「模型配置 · 对话」页）
          setNeedModelSetup(true);
          setSettingsOpen(true);
          return;
        }
        // 首次使用：没有任何个性化画像 且 未看过引导 → 推荐配置
        if (current && (list ?? data.personas ?? []).length === 0 && !onboardingSeen()) {
          setShowRecommend(true);
        }
      })
      .catch(() => {
        if (active) setGatewayStatus('disconnected');
      });

    return () => { active = false; invalidateProfiles(); };
  }, [refreshPersonas]);

  useEffect(() => {
    let active = true;
    // 【本机补丁】同步一次「记着的模型」，让下拉按钮上直接显示当前模型名。
    // 失败无所谓（中转没开时下拉里会自己提示），不阻塞主流程。
    fetchModels()
      .then((r) => { if (active) setModel(r.current || ''); })
      .catch(() => { /* 中转没开 / 接口不可用：保持默认，进页面再点下拉会重试 */ });
    return () => { active = false; };
  }, []);

  const activeSession = sessions.find((s) => s.id === activeSessionId) || null;

  // 最新 sessions 的 ref，供回调里读取而不必进依赖数组（避免闭包过期/频繁重建）
  const sessionsRef = useRef(sessions);
  useEffect(() => { sessionsRef.current = sessions; }, [sessions]);

  // 【本机补丁】当前模型的 ref：startStream 的依赖数组里不想进 model，
  // 否则每换一次模型都要重建回调（会牵动流式闭包）。用 ref 读最新值即可。
  const modelRef = useRef(model);
  useEffect(() => { modelRef.current = model; }, [model]);

  // 当前活跃会话 id 的 ref：供跨标签「谁在用会话 X」查询时即时应答（见挂载 effect）
  const activeIdRef = useRef<string | null>(activeSessionId);
  useEffect(() => { activeIdRef.current = activeSessionId; }, [activeSessionId]);

  // ---- 流式对话：状态与生命周期都放在 App（永不卸载），切页/切 ChatPage 都不中断/丢失 ----
  const [streams, setStreams] = useState<Record<string, StreamState>>({});

  // ---- 手机和电脑共用同一份对话记录 ----
  // 以前对话只存在浏览器 localStorage 里，地址一换就等于换了个网站，两边各存各的。
  // 现在后端存一份：进来拉一次，切回窗口再拉一次；本地改动由 store.saveSessions 自动推上去。
  const streamsRef = useRef(streams);
  useEffect(() => { streamsRef.current = streams; }, [streams]);

  useEffect(() => {
    let retries = 0;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const applyRemote = () => {
      if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
      void pullSessions().then((remote) => {
        if (!remote) {
          // 后端刚重启、或者网络抖一下：别就这么停在本地那份（可能已经是空的）上。
          // 以前这里直接 return，于是"服务还没起来时打开页面"看起来就是记录全没了。
          if (retries < 6) {
            retries += 1;
            retryTimer = setTimeout(applyRemote, 1500 * retries);
          }
          return;
        }
        retries = 0;
        const busy = new Set(Object.keys(streamsRef.current));   // 正在生成的会话先别动
        const byId = new Map(sessionsRef.current.map((s) => [s.id, s] as const));
        let changed = false;
        for (const s of remote) {
          if (busy.has(s.id)) continue;
          const cur = byId.get(s.id);
          if (!cur) { byId.set(s.id, s); changed = true; }
          else if ((s.messages?.length ?? 0) > (cur.messages?.length ?? 0)) { byId.set(s.id, s); changed = true; }
        }
        if (!changed) return;
        const next = [...byId.values()].sort((a, b) => (b.created || 0) - (a.created || 0));
        saveSessions(next);
        setSessions(next);
      });
    };
    applyRemote();
    const onShow = () => { if (document.visibilityState === 'visible') applyRemote(); };
    document.addEventListener('visibilitychange', onShow);
    window.addEventListener('focus', onShow);
    return () => {
      document.removeEventListener('visibilitychange', onShow);
      window.removeEventListener('focus', onShow);
      if (retryTimer) clearTimeout(retryTimer);
    };
    // 只挂一次：里面读的都是 ref，不跟着 sessions/streams 重建
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const streamCtl = useRef<Record<string, AbortController>>({});
  const streamAcc = useRef<Record<string, { content: string; thinking: string; thinkingTotal: number; progress: string; steps: ThinkStep[]; questions: ChatQuestion[]; stepsKey?: string }>>({});
  const finalizers = useRef(new Map<string, { owner: object; finish: () => void; timer?: ReturnType<typeof setTimeout> }>());
  const answeredRef = useRef<Set<string>>(new Set());   // 已提交答案的 question id：重放/恢复不再重现
  // ---- 打字机：分批到达的 token 按节奏吐给界面 ----
  const typingBuf = useRef<Record<string, string>>({});
  const typingTimer = useRef<Record<string, ReturnType<typeof setInterval>>>({});
  const TYPING_INTERVAL = 12;          // 每 tick 间隔 ms（短回复约 83 字/秒：快且有逐字感）

  const pumpTyping = (sessionId: string) => {
    const buf = typingBuf.current[sessionId] || '';
    if (!buf) { clearTyping(sessionId); return; }
    // 动态步长：<80 字逐字吐（83字/秒），每满 80 字每 tick 多吐 1 字，长文更快
    const step = Math.max(1, Math.floor(buf.length / 80));
    const take = buf.slice(0, step);
    typingBuf.current[sessionId] = buf.slice(step);
    const a = streamAcc.current[sessionId]; if (!a) { clearTyping(sessionId); return; }
    a.content += take;
    setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], content: a.content, lastChunkAt: Date.now() } } : p));
  };
  const startTypingPump = (sessionId: string) => {
    if (typingTimer.current[sessionId]) return;
    typingTimer.current[sessionId] = setInterval(() => pumpTyping(sessionId), TYPING_INTERVAL);
  };
  const ensureTypingPump = (sessionId: string) => {
    if (!typingTimer.current[sessionId]) startTypingPump(sessionId);
  };
  const clearTyping = (sessionId: string) => {
    const t = typingTimer.current[sessionId];
    if (t) { clearInterval(t); delete typingTimer.current[sessionId]; }
  };
  /** 收尾冲刷：把剩余队列立刻吐完（避免结束瞬间内容被截断）。 */
  const flushTyping = (sessionId: string) => {
    clearTyping(sessionId);
    const buf = typingBuf.current[sessionId] || '';
    if (!buf) return;
    typingBuf.current[sessionId] = '';
    const a = streamAcc.current[sessionId]; if (!a) return;
    a.content += buf;
    setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], content: a.content, lastChunkAt: Date.now() } } : p));
  };

  const appendAssistant = useCallback((sessionId: string, msg: ChatMessage, sessionKey?: string) => {
    setSessions((prev) => {
      const next = prev.map((s) =>
        s.id === sessionId
          ? { ...s, messages: [...s.messages, msg], sessionKey: sessionKey || s.sessionKey, pendingTurnId: undefined }
          : s);
      saveSessions(next);
      return next;
    });
  }, []);

  const clearStream = useCallback((sessionId: string) => {
    const pending = finalizers.current.get(sessionId);
    if (pending?.timer) clearTimeout(pending.timer);
    finalizers.current.delete(sessionId);
    // 打字机收尾：剩余队列立刻吐出，避免结束瞬间内容被截断
    flushTyping(sessionId);
    delete streamCtl.current[sessionId];
    delete streamAcc.current[sessionId];
    setStreams((prev) => {
      const next = { ...prev };
      delete next[sessionId];
      return next;
    });
  }, []);

  const finalizeStream = useCallback((sessionId: string, owner: typeof streamAcc.current[string],
    sessionKey?: string, error?: Error) => {
    if (streamAcc.current[sessionId] !== owner || finalizers.current.has(sessionId)) return;
    const pending: { owner: object; finish: () => void; timer?: ReturnType<typeof setTimeout> } = {
      owner,
      finish: () => {
        if (finalizers.current.get(sessionId) !== pending || streamAcc.current[sessionId] !== owner) return;
        finalizers.current.delete(sessionId);
        if (pending.timer) clearTimeout(pending.timer);
        flushTyping(sessionId);
        // 步骤是对象，必须转成人话再落盘：直接 join 出来是「[object Object]」。
        const flow = stepLines(owner.steps);
        // 有的轮次干完活就收工、一个字的回复都不给，气泡里只剩一个空面板——
        // 没人知道它到底做完没有。给一句话交代清楚，比留白强。
        const silentNote = !owner.content.trim() && flow
          ? '这一轮没有返回文字，但做了下面这些步骤；结果多半已经写进文件里了，去「产出」里找。'
          : '';
        appendAssistant(sessionId, {
          role: 'assistant', content: (silentNote ? silentNote : owner.content) + (error
            // 自动暂停是给人看的整句话，前面再加「Error:」反而像程序崩了
            ? `\n\n${error.message.startsWith('⏸️') ? error.message : `Error: ${error.message}`}`
            : ''),
          thinking: owner.thinking || undefined,
          activity: flow || undefined,
          questions: owner.questions.length ? [...owner.questions] : undefined,
        }, sessionKey);
        clearStream(sessionId);
        try { sessionStorage.removeItem(`easel_pending_turn:${sessionId}`); } catch {}
      },
    };
    finalizers.current.set(sessionId, pending);
    const poll = () => {
      if (finalizers.current.get(sessionId) !== pending || streamAcc.current[sessionId] !== owner) return;
      if (typingBuf.current[sessionId] && document.visibilityState !== 'hidden') {
        pending.timer = setTimeout(poll, 60);
      } else pending.finish();
    };
    poll();
  }, [appendAssistant, clearStream]);

  useEffect(() => {
    const handleVisibility = () => {
      if (document.visibilityState !== 'hidden') return;
      for (const sessionId of Object.keys(streamAcc.current)) flushTyping(sessionId);
      for (const pending of [...finalizers.current.values()]) pending.finish();
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => document.removeEventListener('visibilitychange', handleVisibility);
  }, []);

  const closeQuestion = useCallback((sessionId: string, closed: { id: string; status: string }) => {
    const owner = streamAcc.current[sessionId];
    if (owner) {
      owner.questions = owner.questions.map(question => question.id === closed.id
        ? { ...question, status: closed.status } : question);
      setStreams(previous => previous[sessionId] ? { ...previous,
        [sessionId]: { ...previous[sessionId], questions: [...owner.questions] } } : previous);
    }
    setSessions(previous => {
      const updated = previous.map(session => session.id === sessionId ? { ...session,
        messages: session.messages.map(message => ({ ...message, questions: message.questions?.map(question =>
          question.id === closed.id ? { ...question, status: closed.status } : question) })) } : session);
      saveSessions(updated);
      return updated;
    });
  }, []);

  const receiveQuestion = useCallback((sessionId: string, owner: typeof streamAcc.current[string], q: ChatQuestion) => {
    if (streamAcc.current[sessionId] !== owner || answeredRef.current.has(q.id) || owner.questions.some(question => question.id === q.id)) return;
    owner.questions.push({ ...q, status: q.status || 'pending' });
    setStreams(previous => previous[sessionId] ? { ...previous,
      [sessionId]: { ...previous[sessionId], questions: [...owner.questions] } } : previous);
    void questionStatus([q.id]).then(states => {
      const status = states[q.id]?.status;
      if (status && status !== 'pending' && status !== 'unknown') closeQuestion(sessionId, { id: q.id, status });
    });
  }, [closeQuestion]);

  // 启动一次流式（fetch + 累积 + 回调）——只管流，不动消息列表
  const startStream = useCallback((
    sessionId: string,
    text: string,
    persona: string | undefined,
    attachments: UploadedFile[] = [],
  ) => {
    const turnId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    try { sessionStorage.setItem(`easel_pending_turn:${sessionId}`, turnId); } catch { /* ignore */ }
    setSessions((prev) => {
      const next = prev.map((s) => (s.id === sessionId ? { ...s, pendingTurnId: turnId } : s));
      saveSessions(next); return next;
    });
    const owner = { content: '', thinking: '', thinkingTotal: 0, progress: '', steps: [] as ThinkStep[], questions: [] as ChatQuestion[] };
    streamAcc.current[sessionId] = owner;
    // 进度行：本轮起点 + 最近一次真实输出时间（存进 StreamState，切页/重挂载都不重置）
    const startedAt = Date.now();
    setStreams((prev) => ({ ...prev, [sessionId]: { content: '', thinking: '', activity: '', questions: [], startedAt, thinkingTotal: 0, lastChunkAt: startedAt } }));
    // 打字机队列：流式事件按批到达（OpenClaw 攒批），前端按字符节奏显示，体验逐字浮现。
    typingBuf.current[sessionId] = '';
    startTypingPump(sessionId);
    streamCtl.current[sessionId] = streamChat(
      text, persona, sessionId,
      (chunk) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        // 不直接追加 content——进打字机队列，pump 按节奏吐出（切会话不中断，队列归属 sessionId）
        typingBuf.current[sessionId] = (typingBuf.current[sessionId] || '') + chunk;
        ensureTypingPump(sessionId);
      },
      (sessionKey) => {
        // done 不能立即 flush——token 和 done 几乎同时到达（OpenClaw 攒批），
        // 立即 flush 会把整包瞬间冲出，打字机白做。等队列吐完再落盘。
        finalizeStream(sessionId, owner, sessionKey);
      },
      (err) => {
        finalizeStream(sessionId, owner, undefined, err);
      },
      (thinkChunk) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        a.thinking = (a.thinking + thinkChunk).slice(-4000);
        // thinkingTotal 单独累加：thinking 只保留末尾 4000 字，进度行要显示真实累计字数
        a.thinkingTotal += thinkChunk.length;
        // 有真实思考流 → 清掉防呆提示（不再显示「未卡住」）
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], thinking: a.thinking, thinkingTotal: a.thinkingTotal, lastChunkAt: Date.now(), stillWorking: undefined } } : p));
      },
      (status) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        if (a.steps[a.steps.length - 1]?.name !== status) a.steps.push({ id: `act-${a.steps.length}`, name: status, status: 'running' });
        // 有真实活动状态 → 清掉防呆提示，让真实状态占据活动行
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], activity: status, lastChunkAt: Date.now(), stillWorking: undefined } } : p));
      },
      // onInterrupted：SSE 被中断（长任务时代理掐断），但后端仍在跑并会落盘完整结果。
      // streamChat 会按 eventId 自动重连并补发遗漏事件；这里只更新用户可见状态。
      () => {
        if (streamAcc.current[sessionId] !== owner) return;
        setStreams((p) => (p[sessionId]
          ? { ...p, [sessionId]: { ...p[sessionId], activity: '⏳ 连接中断，正在自动续接…' } } : p));
      },
      turnId,
      false,
      undefined,
      attachments,
      (q) => {
        // ask_user 问答题：追加进流式状态（去重），ChatPage 渲染为选项卡片
        // 重放可能带已解决/已过期的旧问题，先查状态只留 pending（失败则保留）
        receiveQuestion(sessionId, owner, q);
      },
      // onHeartbeat：防呆心跳（30s 静默）。只设独立的「未卡住」提示，绝不写 activity/thinking → 不顶掉真实状态。
      (note) => { if (streamAcc.current[sessionId] === owner) setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], stillWorking: note } } : p)); },
      // onProgress：流式期间的实时增量（后端把 commentary_update 的累积正文做前缀差分推过来）。
      // 只进「思考进度」行，绝不写 content/thinking → 不会污染最终消息、不会和正文重复；累计上限 4000 字。
      (chunk) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        a.progress = (a.progress + chunk).slice(-4000);
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], progress: a.progress, lastChunkAt: Date.now() } } : p));
      },
      // onSteps：本轮工具调用流水（后端从 openclaw 审计库轮询）。这是「进行到第几步」的唯一来源。
      (list) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        const key = list.map((s) => `${s?.id}:${s?.status}:${s?.dur_ms ?? ''}`).join('|');
        if (a.stepsKey === key) return;      // 内容没变就不触发重渲染
        a.stepsKey = key;
        a.steps = list;
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], steps: a.steps, lastChunkAt: Date.now() } } : p));
      },
      modelRef.current,   // 本轮模型（本机补丁）：空串则后端用 .env 记着的那个
      (closed) => closeQuestion(sessionId, closed),
    );
  }, [finalizeStream, closeQuestion, receiveQuestion]);

  // 刷新/重开页面后按 eventId=0 重放当前 job，再继续实时 tail；旧任务无事件日志时退回最终快照。
  const resumePendingTurn = useCallback((sessionId: string) => {
    if (streamCtl.current[sessionId] || streamAcc.current[sessionId]) return;  // 本标签正在跑，不插手
    const s = sessionsRef.current.find((x) => x.id === sessionId);
    const last = s?.messages[s.messages.length - 1];
    if (!last || last.role !== 'user') return;   // 没有悬空的用户消息 = 无需恢复
    let turnId = s.pendingTurnId;
    try { turnId = sessionStorage.getItem(`easel_pending_turn:${sessionId}`) || turnId; } catch { /* use persisted id */ }
    const owner = { content: '', thinking: '', thinkingTotal: 0, progress: '', steps: [] as ThinkStep[], questions: [] as ChatQuestion[] };
    streamAcc.current[sessionId] = owner;
    // 接回上一轮：计时从「接回时刻」起算（原轮次的开始时间已不可考），进度行照常可用
    const startedAt = Date.now();
    setStreams((p) => ({ ...p, [sessionId]: { content: '', thinking: '', activity: '⏳ 正在接回上一轮结果…', questions: [], startedAt, thinkingTotal: 0, lastChunkAt: startedAt } }));
    typingBuf.current[sessionId] = '';
    startTypingPump(sessionId);
    if (!turnId) {
      void fetchLastTurn(sessionId).then((r) => {
        if (streamAcc.current[sessionId] !== owner) return;
        if (r.status === 'done') appendAssistant(sessionId, { role: 'assistant', content: r.text || '（无输出）' });
        clearStream(sessionId);
      }).catch(() => { if (streamAcc.current[sessionId] === owner) clearStream(sessionId); });
      return;
    }
    streamCtl.current[sessionId] = streamChat(
      '', undefined, sessionId,
      (chunk) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        typingBuf.current[sessionId] = (typingBuf.current[sessionId] || '') + chunk;
        ensureTypingPump(sessionId);
      },
      (sessionKey) => {
        finalizeStream(sessionId, owner, sessionKey);
      },
      (err) => {
        finalizeStream(sessionId, owner, undefined, err);
      },
      // 接回流：重放/续接到的思考也要推进界面（原来只写 ref 不推 state，进度行与思考块会一直是空的）
      (chunk) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        a.thinking = (a.thinking + chunk).slice(-4000);
        a.thinkingTotal += chunk.length;
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], thinking: a.thinking, thinkingTotal: a.thinkingTotal, lastChunkAt: Date.now(), stillWorking: undefined } } : p));
      },
      (status) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        if (a.steps[a.steps.length - 1]?.name !== status) a.steps.push({ id: `act-${a.steps.length}`, name: status, status: 'running' });
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], activity: status, lastChunkAt: Date.now() } } : p));
      },
      () => { if (streamAcc.current[sessionId] === owner) setStreams((p) => (p[sessionId]
        ? { ...p, [sessionId]: { ...p[sessionId], activity: '⏳ 正在自动续接…' } } : p)); },
      turnId,
      true,
      () => {
        // The event log may disappear after a backend restart. Prefer the
        // completed per-session snapshot; otherwise terminate stale recovery.
        void fetchLastTurn(sessionId, turnId).then((r) => {
          if (streamAcc.current[sessionId] !== owner) return;
          if (r.status === 'done') {
            appendAssistant(sessionId, { role: 'assistant', content: r.text || '（无输出）' });
          } else {
            appendAssistant(sessionId, {
              role: 'assistant',
              content: '上一轮任务记录不可恢复，执行结果尚未确认。请先检查已有结果及外部操作记录，再决定是否发起新任务。',
            });
          }
          clearStream(sessionId);
          try { sessionStorage.removeItem(`easel_pending_turn:${sessionId}`); } catch { /* ignore */ }
        }).catch(() => {
          if (streamAcc.current[sessionId] !== owner) return;
          appendAssistant(sessionId, {
            role: 'assistant', content: '暂时无法读取上一轮结果。请先核验已有结果，不要直接重复执行外部操作。',
          });
          clearStream(sessionId);
        });
      },
      undefined,   // attachments: 恢复轮次无新附件
      (q) => {
        receiveQuestion(sessionId, owner, q);
      },
      // onHeartbeat：同上，独立的「未卡住」提示，不覆盖 activity/thinking。
      (note) => { if (streamAcc.current[sessionId] === owner) setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], stillWorking: note } } : p)); },
      // onProgress：同上（接回流里的 progress 事件同样只喂进度行）。
      (chunk) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        a.progress = (a.progress + chunk).slice(-4000);
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], progress: a.progress, lastChunkAt: Date.now() } } : p));
      },
      // onSteps：本轮工具调用流水（后端从 openclaw 审计库轮询）。这是「进行到第几步」的唯一来源。
      (list) => {
        const a = streamAcc.current[sessionId]; if (a !== owner) return;
        const key = list.map((s) => `${s?.id}:${s?.status}:${s?.dur_ms ?? ''}`).join('|');
        if (a.stepsKey === key) return;      // 内容没变就不触发重渲染
        a.stepsKey = key;
        a.steps = list;
        setStreams((p) => (p[sessionId] ? { ...p, [sessionId]: { ...p[sessionId], steps: a.steps, lastChunkAt: Date.now() } } : p));
      },
      modelRef.current,   // 断线重连补跑同一轮：沿用同一个模型，别中途换
      (closed) => closeQuestion(sessionId, closed),
    );
  }, [appendAssistant, clearStream, finalizeStream, closeQuestion, receiveQuestion]);

  // 活跃会话确定后（含挂载首刷）尝试恢复它悬空的一轮
  useEffect(() => {
    if (activeSessionId) resumePendingTurn(activeSessionId);
  }, [activeSessionId, resumePendingTurn]);

  // 落用户消息（可选先把 messages 截断到 truncateAt）→ 启动流。retry/edit 都走这里。
  const sendUserAndStream = useCallback((
    sessionId: string,
    displayText: string,
    attachments: UploadedFile[] = [],
    legacyAgentText?: string,
    truncateAt?: number,
    breakdownMeta?: BreakdownMeta,
  ) => {
    const visible = displayText.trim();
    const agentMessage = (legacyAgentText || displayText).trim();
    if ((!agentMessage && attachments.length === 0) || streamCtl.current[sessionId] || streamAcc.current[sessionId]) return;
    const cur = sessionsRef.current.find((s) => s.id === sessionId);
    const persona = availablePersona(cur?.persona || selectedPersona, personasLoaded ? personas : null) || undefined;
    setSessions((prev) => {
      const next = prev.map((s) => {
        if (s.id !== sessionId) return s;
        const base = truncateAt != null ? s.messages.slice(0, truncateAt) : s.messages;
        const updated = {
          ...s,
          messages: [...base, {
            role: 'user',
            content: visible,
            ...(attachments.length ? { attachments } : {}),
            ...(legacyAgentText && legacyAgentText !== visible ? { agentContent: legacyAgentText } : {}),
            ...(breakdownMeta ? { breakdownMeta } : {}),
          } as ChatMessage],
        };
        updateSessionTitle(updated);
        return updated;
      });
      saveSessions(next);
      return next;
    });
    startStream(sessionId, agentMessage, persona, attachments);
  }, [selectedPersona, startStream, personas, personasLoaded]);

  const handleSendMessage = useCallback((
    sessionId: string,
    displayText: string,
    attachments?: UploadedFile[],
    agentText?: string,
    breakdownMeta?: BreakdownMeta,
  ) => {
    sendUserAndStream(sessionId, displayText, attachments, agentText, undefined, breakdownMeta);
  }, [sendUserAndStream]);

  // 重试/编辑重发：从该用户消息处截断（丢弃它及其之后），用 text 重新发起。
  const handleResend = useCallback((
    sessionId: string,
    userIndex: number,
    displayText: string,
    attachments?: UploadedFile[],
    legacyAgentText?: string,
  ) => {
    sendUserAndStream(sessionId, displayText, attachments, legacyAgentText, userIndex);
  }, [sendUserAndStream]);

  // 选题「做内容」：先按链接把原文/口播读出来，再带着文案新开会话发给模型。
  // 没有链接（或读失败）时退回只给标题，但会明确告诉模型「没读到原文」。
  // 三个入口（仪表盘 / 热点 / 灵感）手里只有标题，传的是字符串；选题卡片那边传的是
  // 完整 TopicRef（带链接、备注）。以前签名只收 TopicRef，字符串进来后 title 取不到，
  // 提示词就成了「围绕选题「未命名」做内容」。这里统一收下两种形态。
  const handleUseTopic = useCallback(async (input: TopicRef | string) => {
    const topic: TopicRef = typeof input === 'string' ? { title: input } : input;
    const url = (topic.url || '').trim();
    let link: LinkReadResult | null = null;
    if (/^https?:\/\//i.test(url)) {
      // 这里原来还会调 setTopicPrep 显示「正在读链接」横幅，但那套界面已经删了，
      // 函数跟着没了，留着就是运行到这一句直接 ReferenceError。
      try {
        link = await readLink(url);
      } catch (e) {
        link = { ok: false, url, error: e instanceof Error ? e.message : '读取链接失败' };
      }
    }
    const prompt = buildTopicPrompt(topic, link);
    const ns = createSession(selectedPersona || undefined);
    setSessions((prev) => { const u = [ns, ...prev]; saveSessions(u); return u; });
    setActiveSessionId(ns.id);
    setCurrentPage('chat');
    sendUserAndStream(ns.id, prompt);
  }, [selectedPersona, sendUserAndStream]);

  const handleStopStream = useCallback((sessionId: string) => {
    const pending = finalizers.current.get(sessionId);
    if (pending) { pending.finish(); return; }
    streamCtl.current[sessionId]?.abort();
    // 告诉后端**真正终止**这一轮 agent 并释放会话锁——否则后端进程还在跑、占着锁，下一句会被拦
    void stopChat(sessionId).catch(() => { /* 后端可能已结束，忽略 */ });
    flushTyping(sessionId);   // 停止时立刻把队列余字吐完，保证已到内容不丢
    const a = streamAcc.current[sessionId];
    if (a && (a.content || a.thinking || a.steps.length)) {
      appendAssistant(sessionId, {
        role: 'assistant',
        content: (a.content || '') + '\n\n_（已停止）_',
        thinking: a.thinking || undefined,
        activity: stepLines(a.steps) || undefined,
        questions: a.questions.length ? [...a.questions] : undefined,
      });
    }
    clearStream(sessionId);
    // 关键：清掉「本轮进行中」标记，否则下一句被判为「上一条还没跑完」拦下
    setSessions((prev) => {
      const next = prev.map((s) => (s.id === sessionId ? { ...s, pendingTurnId: undefined } : s));
      saveSessions(next);
      return next;
    });
    try { sessionStorage.removeItem(`easel_pending_turn:${sessionId}`); } catch { /* ignore */ }
  }, [appendAssistant, clearStream]);

  const handleSessionRename = useCallback((id: string, title: string) => {
    const t = title.trim();
    if (!t) return;
    setSessions((prev) => {
      const next = prev.map((s) => (s.id === id ? { ...s, title: t } : s));
      saveSessions(next);
      return next;
    });
  }, []);

  const handleSessionArchive = useCallback((id: string, archived: boolean) => {
    setSessions((prev) => {
      const next = prev.map((s) => (s.id === id ? { ...s, archived } : s));
      saveSessions(next);
      return next;
    });
    // 归档当前激活会话 → 切到另一个未归档会话或新建
    if (archived && id === activeSessionId) {
      const rest = sessionsRef.current.filter((s) => s.id !== id && !s.archived);
      if (rest.length) {
        setActiveSessionId(rest[0].id);
      } else {
        const ns = createSession(selectedPersona || undefined);
        setSessions((prev) => { const u = [ns, ...prev]; saveSessions(u); return u; });
        setActiveSessionId(ns.id);
      }
      setCurrentPage('chat');
    }
  }, [activeSessionId, selectedPersona]);

  const handleNewChat = useCallback(() => {
    setBreakdownMode(false);
    const newSession = createSession(selectedPersona || undefined);
    setSessions((prev) => {
      const updated = [newSession, ...prev];
      saveSessions(updated);
      return updated;
    });
    setActiveSessionId(newSession.id);
    setCurrentPage('chat');
  }, [selectedPersona]);

  const navigatePage = useCallback((page: Page) => {
    if (page === 'breakdown') {
      const cur = sessionsRef.current.find((s) => s.id === activeSessionId);
      if (!cur || cur.messages.length > 0) {
        const ns = createSession(selectedPersona || undefined);
        setSessions((prev) => {
          const u = [ns, ...prev];
          saveSessions(u);
          return u;
        });
        setActiveSessionId(ns.id);
      }
      setBreakdownMode(true);
      setCurrentPage('chat');
      return;
    }
    setCurrentPage(page);
  }, [activeSessionId, selectedPersona]);

  const handleSessionSelect = useCallback((id: string) => {
    setActiveSessionId(id);
    const target = sessions.find(s => s.id === id);
    if (target) {
      setSelectedPersona(target.persona || '');
    }
    setCurrentPage('chat');
  }, [sessions]);

  const handleSessionDelete = useCallback((id: string) => {
    if (!window.confirm('确定删除这条对话？')) return;

    const target = sessionsRef.current.find((s) => s.id === id);
    const wasRunning = Boolean(streamCtl.current[id]);
    const stopped = wasRunning
      ? stopChat(id).catch(() => ({ stopped: false }))
      : Promise.resolve({ stopped: false });
    streamCtl.current[id]?.abort();   // 删除正在流式的会话时中止其流
    clearStream(id);
    try { sessionStorage.removeItem(`easel_pending_turn:${id}`); } catch { /* ignore */ }

    if (target?.sessionKey) {
      // Do not delete OpenClaw's session record while its agent is still
      // writing to it; the stop endpoint waits for backend cleanup first.
      void stopped.then(() => deleteRemoteSession(target.sessionKey as string)).catch(() => {});
    }

    // 先记账再存：后端按 id 取并集，不单独告诉它"这条删了"，下次拉取会原样复活。
    markSessionDeleted(id);
    setSessions((prev) => {
      const updated = prev.filter((s) => s.id !== id);
      saveSessions(updated);

      if (id === activeSessionId) {
        if (updated.length > 0) {
          setActiveSessionId(updated[0].id);
        } else {
          const newSession = createSession();
          updated.unshift(newSession);
          saveSessions(updated);
          setActiveSessionId(newSession.id);
        }
      }
      return updated;
    });
  }, [activeSessionId, clearStream]);

  // 首次引导：跳过（用通用模式）
  const dismissRecommend = useCallback(() => {
    localStorage.setItem(ONBOARDING_SEEN_KEY, '1');
    setShowRecommend(false);
  }, []);

  // 打开引导向导
  const openWizard = useCallback(() => {
    setShowRecommend(false);
    setShowWizard(true);
  }, []);

  // 画像创建完成
  const handleProfileCreated = useCallback((name: string) => {
    localStorage.setItem(ONBOARDING_SEEN_KEY, '1');
    setShowWizard(false);
    refreshPersonas().then((list) => {
      if (list === null) return;
      setSelectedPersona(name);
      // 用新画像开一个新会话
      const newSession = createSession(name);
      setSessions((prev) => {
        const updated = [newSession, ...prev];
        saveSessions(updated);
        return updated;
      });
      setActiveSessionId(newSession.id);
      setCurrentPage('profile');
    }).catch(() => {});
  }, [refreshPersonas]);

  // 画像删除完成：刷新列表 + 若删的是当前选中的则清空选择
  const handleProfileDeleted = useCallback((name: string) => {
    setPersonas((list) => list.filter((p) => p.name !== name));
    setSelectedPersona((cur) => (cur === name ? '' : cur));
    void refreshPersonas().catch(() => {});
  }, [refreshPersonas]);

  // 流式生命周期在 App，页面切换随意——ChatPage 可自由卸载/重挂，回来从 props 读流式态即可。
  const renderPage = () => {
    switch (currentPage) {
      case 'dashboard':
        return (
          <DashboardPage
            persona={selectedPersona}
            gatewayStatus={gatewayStatus}
            apiDirect={apiDirect}
            agentRuntime={agentRuntime}
            onNavigate={navigatePage}
            onUseTopic={handleUseTopic}
          />
        );
      case 'chat':
        return activeSession ? (
          <ChatPage
            apiDirect={apiDirect}
            persona={selectedPersona}
            key={activeSession.id}
            session={activeSession}
            stream={streams[activeSession.id]}
            breakdownMode={breakdownMode}
            onBreakdownModeChange={setBreakdownMode}
            onSend={(displayText, attachments, agentText, breakdownMeta) =>
              handleSendMessage(activeSession.id, displayText, attachments, agentText, breakdownMeta)
            }
            onStop={() => handleStopStream(activeSession.id)}
            onWarm={() => requestWarm(activeSession.id)}
            model={model}
            onModelChange={setModel}
            onResend={(userIndex, displayText, attachments, legacyAgentText) => handleResend(
              activeSession.id, userIndex, displayText, attachments, legacyAgentText,
            )}
            onQuestionAnswered={(qid) => {
              answeredRef.current.add(qid);
              closeQuestion(activeSession.id, { id: qid, status: 'answered' });
              // 已答题从流式状态中移除——切走/切回会话都不再重现（组件内部 state 会在重挂时清零，只藏不移除没用）
              const a = streamAcc.current[activeSession.id];
              if (a) {
                const before = a.questions.length;
                const kept = a.questions.filter((q) => q.id !== qid);
                if (kept.length !== before) {
                  a.questions = kept;
                  setStreams((p) => {
                    const cur = p[activeSession.id];
                    if (!cur) return p;
                    return { ...p, [activeSession.id]: { ...cur, questions: [...kept] } };
                  });
                }
              }
            }}
            onQuestionClosed={(id, status) => closeQuestion(activeSession.id, { id, status })}
          />
        ) : null;
      case 'trends':
        return <TrendsPage onUseTopic={handleUseTopic} />;
      case 'arena':
        return (
          <ArenaPage
            launchPayload={arenaLaunch}
            onSendToChat={(prompt) => {
              const ns = createSession(selectedPersona || undefined);
              setSessions((prev) => { const u = [ns, ...prev]; saveSessions(u); return u; });
              setActiveSessionId(ns.id);
              setCurrentPage('chat');
              sendUserAndStream(ns.id, prompt);
            }}
            onOpenOutput={(rel) => openArtifact(rel)}
          />
        );
      case 'ideas':
        return (
          <IdeasPage
            onUseTopic={handleUseTopic}
            onLaunchArena={(payload) => {
              setArenaLaunch(payload);
              setCurrentPage('arena');
            }}
          />
        );
      case 'calendar':
        return <CalendarPage onOpenArtifact={openArtifact} />;
      case 'publish':
        return <PublishPage persona={selectedPersona} />;
      case 'douyin':
        return <DouyinPage />;
      case 'overseas':
        return <OverseasPage />;
      case 'skills':
        return <SkillPage persona={selectedPersona} />;
      case 'outputs':
        return <OutputsPage jumpPath={outputsJump} onJumpHandled={clearOutputsJump} />;
      case 'accounts':
        return <AccountsPage />;
      case 'profile':
        return <ProfilePage persona={selectedPersona} onUsePersona={handlePersonaChange} onNewProfile={() => setShowWizard(true)} onDeleted={handleProfileDeleted} loadPersonas={refreshPersonas} />;
      default:
        return null;
    }
  };

  const handlePersonaChange = useCallback((persona: string) => {
    setSelectedPersona(persona);
    setCurrentPage('chat');
    const cur = sessionsRef.current.find((s) => s.id === activeSessionId);
    if (cur && cur.messages.length === 0) {
      setSessions((prev) => {
        const updated = prev.map((s) =>
          s.id === activeSessionId ? { ...s, persona: persona || undefined } : s);
        saveSessions(updated);
        return updated;
      });
      return;
    }
    const newSession = createSession(persona || undefined);
    setSessions((prev) => {
      const updated = [newSession, ...prev];
      saveSessions(updated);
      return updated;
    });
    setActiveSessionId(newSession.id);
  }, [activeSessionId]);

  return (
    <div className="app-layout">
      <Sidebar
        personas={personas}
        selectedPersona={selectedPersona}
        onPersonaChange={handlePersonaChange}
        onNewProfile={() => setShowWizard(true)}
        currentPage={currentPage}
        onPageChange={navigatePage}
        sessions={sessions}
        activeSessionId={activeSessionId}
        onSessionSelect={handleSessionSelect}
        onSessionDelete={handleSessionDelete}
        onSessionRename={handleSessionRename}
        onSessionArchive={handleSessionArchive}
        onNewChat={handleNewChat}
        gatewayStatus={gatewayStatus}
        apiDirect={apiDirect}
        agentRuntime={agentRuntime}
        onOpenSettings={() => setSettingsOpen(true)}
      />
      <main className="main-content">
        {sessionSaveError && <div className="notice-error" role="alert">会话未能写入浏览器存储，内容仍保留在当前页面。请检查存储空间或权限。<button className="btn btn-sm" onClick={() => setSessionSaveError(false)}>关闭提示</button></div>}
        {(['trends', 'ideas', 'calendar', 'publish', 'breakdown'] as Page[]).includes(currentPage) && (
          <SubNav current={currentPage} onNavigate={navigatePage} />
        )}
        <div className="page-host">
          {renderPage()}
        </div>
      </main>

      {/* 首次使用：推荐配置画像 */}
      {showRecommend && (
        <div className="overlay">
          <div className="modal" style={{ width: 420, maxWidth: '100%', textAlign: 'center' }}>
            <div style={{ fontSize: 40 }}>👋</div>
            <h2 style={{ margin: '12px 0 8px', fontSize: 20 }}>欢迎使用 Easel</h2>
            <p style={{ color: 'var(--text-secondary)', fontSize: 14, lineHeight: 1.6 }}>
              配置你的账号画像，生成的内容会更贴合你的风格、受众和平台调性。<br />
              大约 2 分钟，也可以随时在侧栏「+ 新建画像」补配。
            </p>
            <div style={{ display: 'flex', gap: 10, marginTop: 20, justifyContent: 'center' }}>
              <button className="btn" onClick={dismissRecommend}>先用通用模式</button>
              <button className="btn btn-primary" onClick={openWizard}>开始配置</button>
            </div>
          </div>
        </div>
      )}

      {/* 画像配置向导 */}
      {showWizard && (
        <OnboardingWizard onClose={() => setShowWizard(false)} onCreated={handleProfileCreated} />
      )}

      {/* 设置（统一入口：模型配置 · 环境安装 · 更多设置） */}
      {settingsOpen && (
        <SettingsPanel
          banner={needModelSetup
            ? '还没有配置模型 —— 填一个 API Key 才能开始对话。保存后会自动同步配置并重启网关。'
            : ''}
          onClose={() => {
            setSettingsOpen(false);
            setNeedModelSetup(false);
            void fetchStatus().then((data) => {
              setApiDirect(data.transport === 'api');
              setAgentRuntime(data.runtime || 'openclaw');
              setGatewayStatus(data.gateway ? 'connected' : 'disconnected');
            }).catch(() => setGatewayStatus('disconnected'));
          }}
        />
      )}
    </div>
  );
}
