import { useState, useEffect, useRef, useCallback } from 'react';
import { streamChat, stopChat, fetchLastTurn, readLink, createIdea } from '../lib/api';
import type { LinkReadResult } from '../lib/api';
import { renderMarkdown } from '../lib/sanitize';
import { IconFire, IconIdea, IconSkills, IconStop, IconSend, IconChat } from './icons';

export interface BreakdownMsg {
  role: 'user' | 'assistant';
  content: string;
  displayText?: string;
  ts: number;
}

interface BreakdownPageProps {
  persona: string;
  model?: string;
  onOpenInChat?: (sessionId: string, messages: BreakdownMsg[], title: string) => void;
}

interface PersistedBreakdown {
  sessionId: string;
  input: string;
  linkData: LinkReadResult | null;
  messages: BreakdownMsg[];
  pendingTurnId?: string;
  updatedAt: number;
}

const STORAGE_KEY = 'easel_breakdown_state_v1';

const QUICK_FOLLOWUPS = [
  '按第 1 个选题写完整脚本',
  '拆解开头前 10 秒逐句节奏',
  '改成我的画像口吻重写',
  '提炼 5 个可直接用的爆款标题',
];

function extractUrl(raw: string): string {
  const m = raw.match(/https?:\/\/[^\s<>"']+/i);
  return m ? m[0].replace(/[，。！？；：、,.!?;:)\]}）】》]+$/g, '') : '';
}

function fmtNum(n?: number | null): string {
  if (typeof n !== 'number' || Number.isNaN(n)) return '—';
  if (Math.abs(n) >= 10000) return `${(n / 10000).toFixed(1).replace(/\.0$/, '')}万`;
  return String(n);
}

function fmtDur(sec?: number): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '';
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m > 0 ? `${m}分${String(s).padStart(2, '0')}秒` : `${s}秒`;
}

function deriveTitle(
  linkData: LinkReadResult | null,
  messages: BreakdownMsg[],
  input: string,
): string {
  const linkTitle = (linkData?.title || '').trim();
  if (linkTitle && !/^抖音视频\s+\d+$/.test(linkTitle)) {
    return linkTitle.slice(0, 40);
  }
  const firstReply = messages.find((m) => m.role === 'assistant')?.content || '';
  for (const rawLine of firstReply.split('\n')) {
    const line = rawLine.replace(/^[#>*\-\d.\s]+/, '').replace(/\*\*/g, '').trim();
    if (!line || line.startsWith('【技能】') || line === '---' || line.startsWith('〔下一步〕')) continue;
    if (/^(一句话概括|数据说明)/.test(line)) continue;
    return line.slice(0, 40);
  }
  const cleanedInput = input
    .replace(/https?:\/\/\S+/gi, ' ')
    .replace(/^\d+(\.\d+)?\s*复制打开抖音[，,\s]*(看看)?/, '')
    .replace(/\s+/g, ' ')
    .trim();
  return (cleanedInput || '爆款拆解模板').slice(0, 40);
}

function buildBreakdownPrompt(
  rawInput: string,
  persona: string,
  linkData: LinkReadResult | null,
): string {
  const lines: string[] = [
    '你是爆款内容拆解专家。请结合以下素材，用中文分 6 点深度拆解：',
    '1. **一句话概括**',
    '2. **钩子拆解**：开头为什么抓人',
    '3. **结构套路**：分段/节奏/信息编排',
    '4. **为什么会火**：情绪/共鸣/实用/争议点',
    '5. **可复制模板**：把套路抽象成能直接套用的结构框架',
    `6. **借这个套路${persona ? `、结合我的画像「${persona}」` : ''}可做的 3 个选题**`,
    '',
  ];

  if (linkData?.ok) {
    lines.push('【已自动提取的原视频/原内容信息】');
    if (linkData.title) lines.push(`- 标题：${linkData.title}`);
    if (linkData.author) lines.push(`- 作者：${linkData.author}`);
    if (linkData.kind) lines.push(`- 平台类型：${linkData.kind}`);
    if (linkData.duration) lines.push(`- 时长：${fmtDur(linkData.duration)}`);
    if (linkData.published) lines.push(`- 发布时间：${linkData.published.slice(0, 10)}`);
    if (linkData.tags?.length) lines.push(`- 标签：${linkData.tags.map((t) => `#${t}`).join(' ')}`);
    if (linkData.stats) {
      const s = linkData.stats;
      const statBits = [
        s.views != null ? `播放 ${fmtNum(s.views)}` : '',
        s.likes != null ? `点赞 ${fmtNum(s.likes)}` : '',
        s.comments != null ? `评论 ${fmtNum(s.comments)}` : '',
        s.collects != null ? `收藏 ${fmtNum(s.collects)}` : '',
        s.shares != null ? `转发 ${fmtNum(s.shares)}` : '',
      ].filter(Boolean);
      if (statBits.length) lines.push(`- 互动数据：${statBits.join(' ｜ ')}`);
    }
    if (linkData.desc && linkData.desc !== linkData.title) {
      lines.push(`- 文案/简介：${linkData.desc}`);
    }
    if (linkData.transcript) {
      lines.push('');
      lines.push('【视频口播文字稿（已由本机 faster-whisper 自动免费转录；请直接基于完整口播、数据与评论做深度拆解，不要再调用 dbs-video-extract 或要求开通轻抖）】');
      lines.push(linkData.transcript.slice(0, 7500));
      lines.push('【口播文字稿结束】');
    } else {
      const warn = linkData.warnings?.length ? `（说明：${linkData.warnings.join('；')}）` : '';
      lines.push(`- 口播文字稿状态：未获取到逐字口播${warn}。请基于已有标题、文案描述与真实评论客观拆解，不要编造未核实的原片台词。`);
    }
    if (linkData.comments?.length) {
      lines.push('');
      lines.push(`【高赞热评 Top ${Math.min(15, linkData.comments.length)}】`);
      for (const c of linkData.comments.slice(0, 15)) {
        lines.push(`- [赞 ${fmtNum(c.likes)} · 回复 ${fmtNum(c.replies)}] ${c.text}`);
      }
    }
    lines.push('');
    lines.push(`用户原始输入：\n${rawInput}`);
  } else {
    if (linkData && !linkData.ok) {
      lines.push(`（提示：已尝试读取该链接但未能自动抓取：${linkData.error || '未知原因'}；如仍需补充视频或文案请提示用户，不要凭空编造。）`);
      lines.push('');
    }
    lines.push(`待拆解内容：\n${rawInput}`);
  }
  return lines.join('\n');
}

function loadSaved(): PersistedBreakdown | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PersistedBreakdown;
    if (!parsed || typeof parsed !== 'object') return null;
    return {
      sessionId: typeof parsed.sessionId === 'string' ? parsed.sessionId : '',
      input: typeof parsed.input === 'string' ? parsed.input : '',
      linkData: parsed.linkData ?? null,
      messages: Array.isArray(parsed.messages) ? parsed.messages : [],
      pendingTurnId: typeof parsed.pendingTurnId === 'string' ? parsed.pendingTurnId : undefined,
      updatedAt: typeof parsed.updatedAt === 'number' ? parsed.updatedAt : Date.now(),
    };
  } catch {
    return null;
  }
}

function savePersisted(data: PersistedBreakdown | null): void {
  try {
    if (!data) localStorage.removeItem(STORAGE_KEY);
    else localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch { /* ignore quota */ }
}

export default function BreakdownPage({ persona, model, onOpenInChat }: BreakdownPageProps) {
  const initial = useRef<PersistedBreakdown | null>(loadSaved()).current;

  const [sessionId, setSessionId] = useState<string>(initial?.sessionId || '');
  const [input, setInput] = useState<string>(initial?.input || '');
  const [linkData, setLinkData] = useState<LinkReadResult | null>(initial?.linkData ?? null);
  const [messages, setMessages] = useState<BreakdownMsg[]>(initial?.messages || []);
  const [pendingTurnId, setPendingTurnId] = useState<string | undefined>(initial?.pendingTurnId);

  const [loading, setLoading] = useState(false);
  const [stageText, setStageText] = useState('');
  const [streamText, setStreamText] = useState('');
  const [activity, setActivity] = useState('');
  const [errorText, setErrorText] = useState('');
  const [followUp, setFollowUp] = useState('');
  const [toast, setToast] = useState('');

  const ctlRef = useRef<AbortController | null>(null);
  const runNonceRef = useRef(0);
  const recoveredRef = useRef(false);
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  const flash = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(''), 2200);
  }, []);

  // 自动同步到 localStorage，切页不丢结果与追问记录
  useEffect(() => {
    if (!input && !linkData && messages.length === 0 && !sessionId) {
      savePersisted(null);
      return;
    }
    savePersisted({
      sessionId,
      input,
      linkData,
      messages,
      pendingTurnId,
      updatedAt: Date.now(),
    });
  }, [sessionId, input, linkData, messages, pendingTurnId]);

  const startAgentTurn = useCallback((
    sid: string,
    promptToSend: string,
    userMessageToRecord: BreakdownMsg | null,
    opts?: { resumeTurnId?: string; nonce?: number },
  ) => {
    const myNonce = opts?.nonce ?? runNonceRef.current;
    const turnId = opts?.resumeTurnId || `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const isResume = Boolean(opts?.resumeTurnId);

    if (userMessageToRecord) {
      setMessages((prev) => [...prev, userMessageToRecord]);
    }
    setPendingTurnId(turnId);
    setLoading(true);
    setErrorText('');
    setStreamText('');
    setActivity(isResume ? '⏳ 正在接回拆解结果…' : 'AI 正在思考并组织拆解…');
    setStageText(isResume ? '正在接回拆解进度…' : 'AI 正在生成拆解内容…');

    let acc = '';
    const ctl = streamChat(
      promptToSend,
      persona || undefined,
      sid,
      (chunk) => {
        if (runNonceRef.current !== myNonce) return;
        acc += chunk;
        setStreamText(acc);
      },
      () => {
        if (runNonceRef.current !== myNonce) return;
        const finish = (finalText: string) => {
          if (runNonceRef.current !== myNonce) return;
          const clean = finalText.trim();
          if (clean) {
            setMessages((prev) => [...prev, { role: 'assistant', content: clean, ts: Date.now() }]);
          }
          setStreamText('');
          setActivity('');
          setStageText('');
          setLoading(false);
          setPendingTurnId(undefined);
          ctlRef.current = null;
        };
        if (acc.trim()) {
          finish(acc);
        } else {
          void fetchLastTurn(sid, turnId)
            .then((r) => finish(r.text || '（模型未返回内容，请重试）'))
            .catch(() => finish('（模型未返回内容，请重试）'));
        }
      },
      (err) => {
        if (runNonceRef.current !== myNonce) return;
        setErrorText(err.message || '拆解失败，请重试');
        if (acc.trim()) {
          setMessages((prev) => [...prev, { role: 'assistant', content: `${acc.trim()}\n\n_（中断：${err.message}）_`, ts: Date.now() }]);
        }
        setStreamText('');
        setActivity('');
        setStageText('');
        setLoading(false);
        setPendingTurnId(undefined);
        ctlRef.current = null;
      },
      undefined, // onThinking
      (status) => {
        if (runNonceRef.current !== myNonce) return;
        setActivity(status);
      },
      () => {
        if (runNonceRef.current !== myNonce) return;
        setActivity('⏳ 连接抖动，正在自动续接…');
      },
      turnId,
      isResume,
      () => {
        if (runNonceRef.current !== myNonce) return;
        void fetchLastTurn(sid, turnId).then((r) => {
          if (runNonceRef.current !== myNonce) return;
          if (r.status === 'done' && r.text) {
            setMessages((prev) => [...prev, { role: 'assistant', content: r.text, ts: Date.now() }]);
          } else {
            setErrorText('上次生成已失效，请重新发送');
          }
          setStreamText('');
          setActivity('');
          setStageText('');
          setLoading(false);
          setPendingTurnId(undefined);
          ctlRef.current = null;
        }).catch(() => {
          if (runNonceRef.current !== myNonce) return;
          setLoading(false);
          setPendingTurnId(undefined);
        });
      },
      [],
      undefined,
      (note) => {
        if (runNonceRef.current !== myNonce) return;
        setActivity((prev) => prev || note);
      },
      (progressChunk) => {
        if (runNonceRef.current !== myNonce) return;
        if (!acc && progressChunk) {
          setStageText('AI 正在实时输出拆解内容…');
        }
      },
      undefined,
      model || undefined,
    );
    ctlRef.current = ctl;
  }, [persona, model]);

  // 组件挂载时如果发现有未收尾的一轮（用户中途切走又切回来），自动接回结果
  useEffect(() => {
    if (recoveredRef.current) return;
    recoveredRef.current = true;
    const saved = initial;
    if (!saved?.sessionId || !saved?.pendingTurnId) return;
    const last = saved.messages[saved.messages.length - 1];
    if (last?.role === 'assistant') {
      setPendingTurnId(undefined);
      return;
    }
    const nonce = ++runNonceRef.current;
    void fetchLastTurn(saved.sessionId, saved.pendingTurnId).then((r) => {
      if (runNonceRef.current !== nonce) return;
      if (r.status === 'done') {
        if (r.text) {
          setMessages((prev) => [...prev, { role: 'assistant', content: r.text, ts: Date.now() }]);
        }
        setPendingTurnId(undefined);
      } else {
        startAgentTurn(saved.sessionId, '', null, { resumeTurnId: saved.pendingTurnId, nonce });
      }
    }).catch(() => {
      setPendingTurnId(undefined);
    });
    return () => {
      ctlRef.current?.abort();
    };
  }, [initial, startAgentTurn]);

  useEffect(() => {
    return () => {
      ctlRef.current?.abort();
    };
  }, []);

  const stopCurrent = useCallback(() => {
    runNonceRef.current += 1;
    ctlRef.current?.abort();
    ctlRef.current = null;
    if (sessionId) {
      void stopChat(sessionId).catch(() => { /* ignore */ });
    }
    if (streamText.trim()) {
      setMessages((prev) => [...prev, { role: 'assistant', content: `${streamText.trim()}\n\n_（已停止）_`, ts: Date.now() }]);
    }
    setStreamText('');
    setActivity('');
    setStageText('');
    setLoading(false);
    setPendingTurnId(undefined);
  }, [sessionId, streamText]);

  const run = async () => {
    const trimmed = input.trim();
    if (!trimmed || loading) return;

    ctlRef.current?.abort();
    const myNonce = ++runNonceRef.current;
    const sid = `bd-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;

    setSessionId(sid);
    setMessages([]);
    setLinkData(null);
    setStreamText('');
    setErrorText('');
    setFollowUp('');
    setLoading(true);

    const extractedUrl = extractUrl(trimmed);
    const extraText = extractedUrl ? trimmed.replace(extractedUrl, '').trim() : trimmed;
    let fetchedLink: LinkReadResult | null = null;

    if (extractedUrl && extraText.length < 400) {
      setStageText('正在拉取视频数据并用本机 faster-whisper 转录口播（约 15 秒～2 分钟）…');
      setActivity('正在抓取链接内容与热评…');
      try {
        fetchedLink = await readLink(extractedUrl, { asr: true, comments: 20 });
      } catch (e) {
        fetchedLink = {
          ok: false,
          url: extractedUrl,
          error: e instanceof Error ? e.message : '读取链接失败',
        };
      }
      if (runNonceRef.current !== myNonce) return;
      setLinkData(fetchedLink);
    }

    const prompt = buildBreakdownPrompt(trimmed, persona, fetchedLink);
    const userMsg: BreakdownMsg = {
      role: 'user',
      content: prompt,
      displayText: trimmed,
      ts: Date.now(),
    };
    startAgentTurn(sid, prompt, userMsg, { nonce: myNonce });
  };

  const sendFollowUp = (overrideText?: string) => {
    const q = (overrideText ?? followUp).trim();
    if (!q || loading || !sessionId || messages.length === 0) return;
    if (!overrideText) setFollowUp('');
    const myNonce = ++runNonceRef.current;
    const userMsg: BreakdownMsg = {
      role: 'user',
      content: q,
      displayText: q,
      ts: Date.now(),
    };
    startAgentTurn(sessionId, q, userMsg, { nonce: myNonce });
    setTimeout(() => {
      threadEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }, 80);
  };

  const firstAssistant = messages.find((m) => m.role === 'assistant');
  const followUpMessages = messages.slice(2);
  const hasBreakdown = Boolean(firstAssistant);

  const saveToIdeas = async () => {
    if (!firstAssistant) return;
    const title = deriveTitle(linkData, messages, input);
    const extraNotes = followUpMessages
      .filter((m) => m.role === 'assistant')
      .map((m, idx) => `\n\n---\n### 追问深化 ${idx + 1}\n${m.content}`)
      .join('');
    await createIdea({
      title: `拆解模板：${title}`,
      note: `${firstAssistant.content}${extraNotes}`,
      source: '爆款拆解',
      status: 'pending',
      url: linkData?.url || extractUrl(input) || undefined,
      stats: linkData?.stats,
    });
    flash('已存入选题库');
  };

  const clearAll = () => {
    if (loading) stopCurrent();
    setSessionId('');
    setInput('');
    setLinkData(null);
    setMessages([]);
    setPendingTurnId(undefined);
    setStreamText('');
    setActivity('');
    setStageText('');
    setErrorText('');
    setFollowUp('');
    savePersisted(null);
  };

  const handleOpenInChat = () => {
    if (!onOpenInChat || !sessionId || messages.length === 0) return;
    onOpenInChat(sessionId, messages, deriveTitle(linkData, messages, input));
  };

  return (
    <div className="page-scroll breakdown-page">
      <div className="page-head">
        <div>
          <h1 className="page-title"><IconFire size={21} /> 爆款拆解</h1>
          <p className="page-subtitle">
            粘贴抖音/YouTube链接或对标文案：自动抓真实数据与热评、用本机 faster-whisper 免费转口播，拆完可在下方直接追问。
          </p>
        </div>
      </div>

      <div className="breakdown-body">
        <textarea
          className="field"
          style={{ minHeight: 140 }}
          value={input}
          placeholder="把抖音/视频分享文案、链接，或你想拆解的爆款文本粘贴进来…"
          onChange={(e) => setInput(e.target.value)}
        />

        <div className="breakdown-actions">
          {!loading ? (
            <button className="btn btn-primary" disabled={!input.trim()} onClick={() => void run()}>
              <IconSkills size={15} /> {hasBreakdown ? '重新拆解' : '开始拆解'}
            </button>
          ) : (
            <button className="btn btn-danger" onClick={stopCurrent}>
              <IconStop size={14} /> 停止
            </button>
          )}
          {hasBreakdown && (
            <button className="btn" onClick={() => void saveToIdeas()}>
              <IconIdea size={14} /> 存入选题库
            </button>
          )}
          {hasBreakdown && onOpenInChat && (
            <button className="btn" onClick={handleOpenInChat}>
              <IconChat size={14} /> 转入主对话
            </button>
          )}
          {(input || linkData || messages.length > 0) && !loading && (
            <button className="btn btn-ghost" onClick={clearAll}>清空</button>
          )}
        </div>

        {/* 阶段提示条 */}
        {loading && (
          <div className="breakdown-stage">
            <div className="spinner" />
            <div className="breakdown-stage-text">
              <div className="breakdown-stage-main">{stageText || '处理中…'}</div>
              {activity && activity !== stageText && (
                <div className="breakdown-stage-sub">{activity}</div>
              )}
            </div>
          </div>
        )}

        {/* 已提取的视频元数据 + 本地转录口播卡片 */}
        {linkData && (
          <div className="panel breakdown-meta-card">
            <div className="breakdown-meta-head">
              <div className="breakdown-meta-title">
                {linkData.ok ? (linkData.title || '已提取内容') : '链接提取未成功'}
              </div>
              <div className="breakdown-meta-badges">
                {linkData.transcript ? (
                  <span className="badge badge-ok">
                    已本地转录口播（{linkData.transcript.length} 字）
                  </span>
                ) : linkData.ok ? (
                  <span className="badge badge-warn">
                    仅拿到简介/数据（无口播稿）
                  </span>
                ) : (
                  <span className="badge badge-warn">抓取失败</span>
                )}
              </div>
            </div>

            {linkData.ok ? (
              <>
                <div className="breakdown-meta-stats">
                  {linkData.author && <span>作者：{linkData.author}</span>}
                  {linkData.duration ? <span>时长：{fmtDur(linkData.duration)}</span> : null}
                  {linkData.stats?.views != null && <span>播放 {fmtNum(linkData.stats.views)}</span>}
                  {linkData.stats?.likes != null && <span>赞 {fmtNum(linkData.stats.likes)}</span>}
                  {linkData.stats?.comments != null && <span>评 {fmtNum(linkData.stats.comments)}</span>}
                  {linkData.stats?.collects != null && <span>藏 {fmtNum(linkData.stats.collects)}</span>}
                  {linkData.stats?.shares != null && <span>转 {fmtNum(linkData.stats.shares)}</span>}
                  {linkData.comments?.length ? <span>热评 {linkData.comments.length} 条</span> : null}
                </div>
                {linkData.warnings?.length ? (
                  <div className="breakdown-meta-warn">{linkData.warnings.join('；')}</div>
                ) : null}
                {(linkData.transcript || (linkData.comments && linkData.comments.length > 0)) && (
                  <details className="breakdown-transcript-details">
                    <summary>
                      展开查看{linkData.transcript ? '完整口播文字稿' : '已提取内容'}
                      {linkData.comments?.length ? ` & 热评 (${linkData.comments.length})` : ''}
                    </summary>
                    <div className="breakdown-transcript-box">
                      {linkData.transcript && (
                        <>
                          <div className="breakdown-sub-label">口播原文（faster-whisper 本地免费转录）</div>
                          <pre className="breakdown-transcript-pre">{linkData.transcript}</pre>
                        </>
                      )}
                      {linkData.comments && linkData.comments.length > 0 && (
                        <>
                          <div className="breakdown-sub-label">高赞评论摘要</div>
                          <ul className="breakdown-comment-list">
                            {linkData.comments.slice(0, 12).map((c, i) => (
                              <li key={i}>
                                <span className="breakdown-comment-likes">赞 {fmtNum(c.likes)}</span>
                                <span>{c.text}</span>
                              </li>
                            ))}
                          </ul>
                        </>
                      )}
                    </div>
                  </details>
                )}
              </>
            ) : (
              <div className="breakdown-meta-warn">{linkData.error || '未能从链接读取到信息'}</div>
            )}
          </div>
        )}

        {errorText && (
          <div className="pv-pubstate fail" style={{ marginTop: 14 }}>
            {errorText}
          </div>
        )}

        {/* 主拆解结果（支持流式实时呈现 + 完成后固化） */}
        {(firstAssistant || (loading && !hasBreakdown && streamText)) && (
          <div className="panel" style={{ marginTop: 16 }}>
            <div className="panel-title"><IconFire size={14} /> 拆解结果</div>
            <div
              className="skill-body-md"
              dangerouslySetInnerHTML={{
                __html: renderMarkdown(firstAssistant ? firstAssistant.content : streamText),
              }}
            />
          </div>
        )}

        {/* 结果下方直接继续多轮对话 */}
        {hasBreakdown && (
          <div className="breakdown-followup-wrap">
            {followUpMessages.length > 0 && (
              <div className="breakdown-thread">
                {followUpMessages.map((msg, idx) => (
                  <div
                    key={idx}
                    className={`breakdown-msg ${msg.role === 'user' ? 'breakdown-msg-user' : 'breakdown-msg-assistant panel'}`}
                  >
                    {msg.role === 'user' ? (
                      <div className="breakdown-msg-user-bubble">{msg.displayText || msg.content}</div>
                    ) : (
                      <div
                        className="skill-body-md"
                        dangerouslySetInnerHTML={{ __html: renderMarkdown(msg.content) }}
                      />
                    )}
                  </div>
                ))}
              </div>
            )}

            {loading && hasBreakdown && (
              <div className="panel breakdown-msg-assistant" style={{ marginTop: 12 }}>
                {streamText ? (
                  <div
                    className="skill-body-md"
                    dangerouslySetInnerHTML={{ __html: renderMarkdown(streamText) }}
                  />
                ) : (
                  <div className="breakdown-stage-sub">{activity || '正在回复…'}</div>
                )}
              </div>
            )}

            <div className="breakdown-chips">
              {QUICK_FOLLOWUPS.map((chip) => (
                <button
                  key={chip}
                  className="chip"
                  disabled={loading}
                  onClick={() => sendFollowUp(chip)}
                >
                  {chip}
                </button>
              ))}
            </div>

            <div className="breakdown-followup">
              <textarea
                className="field breakdown-followup-input"
                rows={2}
                value={followUp}
                disabled={loading}
                placeholder="继续针对这条拆解往下聊（比如：按第 2 个选题写脚本 / 帮我改开头钩子 / 转成图文故事）… Enter 发送，Shift+Enter 换行"
                onChange={(e) => setFollowUp(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    sendFollowUp();
                  }
                }}
              />
              {!loading ? (
                <button
                  className="btn btn-primary breakdown-followup-send"
                  disabled={!followUp.trim()}
                  onClick={() => sendFollowUp()}
                >
                  <IconSend size={14} /> 发送
                </button>
              ) : (
                <button className="btn btn-danger breakdown-followup-send" onClick={stopCurrent}>
                  <IconStop size={14} /> 停止
                </button>
              )}
            </div>
            <div ref={threadEndRef} />
          </div>
        )}
      </div>

      {toast && <div className="toast ok"><span className="toast-icon">✓</span>{toast}</div>}
    </div>
  );
}
